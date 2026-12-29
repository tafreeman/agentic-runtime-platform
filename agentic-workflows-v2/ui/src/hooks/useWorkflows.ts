import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createWorkflow,
  listWorkflows,
  listWorkflowTemplates,
  getWorkflowDAG,
  getWorkflowEditor,
  listEvaluationDatasets,
} from "../api/client";
import type { WorkflowCreateRequest } from "../api/types";

export function useWorkflows() {
  return useQuery({
    queryKey: ["workflows"],
    queryFn: () => listWorkflows().then((r) => r.workflows),
  });
}

export function useWorkflowTemplates(enabled = true) {
  return useQuery({
    queryKey: ["workflow-templates"],
    queryFn: () => listWorkflowTemplates().then((r) => r.templates),
    enabled,
  });
}

export function useCreateWorkflow() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (request: WorkflowCreateRequest) => createWorkflow(request),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["workflows"] });
    },
  });
}

export function useWorkflowDAG(name: string | undefined) {
  return useQuery({
    queryKey: ["workflow-dag", name],
    queryFn: () => getWorkflowDAG(name!),
    enabled: !!name,
  });
}

export function useWorkflowEditor(name: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ["workflow-editor", name],
    queryFn: () => getWorkflowEditor(name!),
    enabled: enabled && !!name,
  });
}

export function useEvaluationDatasets(enabled = true) {
  return useQuery({
    queryKey: ["evaluation-datasets"],
    queryFn: () => listEvaluationDatasets(),
    enabled,
  });
}
