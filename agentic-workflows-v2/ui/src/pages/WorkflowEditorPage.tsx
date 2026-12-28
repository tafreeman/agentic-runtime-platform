import { useEffect, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import { useParams } from "react-router-dom";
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
import { LiveStatus } from "../components/el/LiveStatus";
import { useApiAvailability } from "../hooks/useApiAvailability";
import { useLiveAnnouncer } from "../hooks/useLiveAnnouncer";
import { useWorkflowEditor } from "../hooks/useWorkflows";
import { formatApiError } from "../lib/apiErrors";
import WorkflowEditorCanvas from "./workflow-editor/WorkflowEditorCanvas";
import WorkflowEditorHeader from "./workflow-editor/WorkflowEditorHeader";
import WorkflowEditorInspector from "./workflow-editor/WorkflowEditorInspector";
import WorkflowEditorValidation from "./workflow-editor/WorkflowEditorValidation";
import { getValidationBadge } from "./workflow-editor/styles";
import { useEditorStepActions } from "./workflow-editor/useEditorStepActions";
import { useWorkflowEditorMutations } from "./workflowEditor/useWorkflowEditorMutations";
import { useWorkflowEditorState } from "./workflowEditor/useWorkflowEditorState";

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
}: Readonly<{ isLoading: boolean; isError: boolean; error: unknown }>) {
  const { announce } = useLiveAnnouncer();
  const errorMessage = isError ? formatApiError(error) : null;
  const showEmpty = !isLoading && !isError;

  useEffect(() => {
    if (isLoading) {
      announce("Loading workflow editor...", { politeness: "polite" });
    } else if (isError) {
      announce(`Unable to load workflow editor. ${errorMessage ?? ""}`, {
        politeness: "assertive",
      });
    } else {
      announce("No workflow editor data available.", { politeness: "polite" });
    }
  }, [isLoading, isError, errorMessage, announce]);
  return (
    <div className="flex flex-1 flex-col items-center justify-center">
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
      <LiveStatus
        tone="alert"
        className={
          isError
            ? "flex flex-col items-center justify-center gap-2 px-6 text-center text-sm text-el-danger"
            : undefined
        }
      >
        {isError ? (
          <>
            <TriangleAlert aria-hidden="true" className="h-5 w-5" />
            <div>Unable to load workflow editor.</div>
            <div className="text-xs text-el-secondary">
              {formatApiError(error)}
            </div>
          </>
        ) : null}
      </LiveStatus>
    </div>
  );
}

export default function WorkflowEditorPage() {
  const { name } = useParams<{ name: string }>();
  const { data, isLoading, isError, error } = useWorkflowEditor(name, true);
  const { apiDown, reason: apiReason } = useApiAvailability();

  const [state, dispatch] = useWorkflowEditorState(data);
  const {
    mode,
    selection,
    draftDocument,
    savedDocument,
    draftSource,
    savedSource,
    issues,
    lastSavedAt,
  } = state;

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
  });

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
        onModeSwitch={actions.handleModeSwitch}
        onValidate={() => validateMutation.mutate()}
        onSave={() => saveMutation.mutate()}
      />

      {showNotice ? (
        <EditorStatusNotice
          isLoading={isLoading}
          isError={isError}
          error={error}
        />
      ) : (
        <div className="grid flex-1 grid-cols-1 items-start gap-4 p-4 xl:grid-cols-[1.12fr_0.98fr]">
          <WorkflowEditorCanvas
            graph={graph}
            mode={mode}
            isReadOnly={isReadOnly}
            selection={selection}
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
    </div>
  );
}
