import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  appendLocalDatasetSample,
  createLocalDataset,
  createWorkflow,
  deleteWorkflow,
  duplicateWorkflow,
  listWorkflows,
  listWorkflowTemplates,
  getWorkflowDAG,
  getWorkflowEditor,
  listEvaluationDatasets,
} from "../api/client";
import type {
  CreateLocalDatasetRequest,
  LocalDatasetSamplePayload,
  WorkflowCreateRequest,
  WorkflowDuplicateRequest,
} from "../api/types";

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

export function useDuplicateWorkflow() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      sourceName,
      request,
    }: {
      sourceName: string;
      request: WorkflowDuplicateRequest;
    }) => duplicateWorkflow(sourceName, request),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["workflows"] });
    },
  });
}

export function useDeleteWorkflow() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => deleteWorkflow(name),
    onSuccess: (_result, name) => {
      void queryClient.invalidateQueries({ queryKey: ["workflows"] });
      queryClient.removeQueries({ queryKey: ["workflow-editor", name] });
      queryClient.removeQueries({ queryKey: ["workflow-dag", name] });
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

export function useCreateLocalDataset() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (request: CreateLocalDatasetRequest) =>
      createLocalDataset(request),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["evaluation-datasets"] });
      void queryClient.invalidateQueries({ queryKey: ["dataset-samples"] });
    },
  });
}

export function useAppendLocalDatasetSample() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      datasetId,
      sample,
    }: {
      datasetId: string;
      sample: LocalDatasetSamplePayload;
    }) => appendLocalDatasetSample(datasetId, sample),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["evaluation-datasets"] });
      void queryClient.invalidateQueries({ queryKey: ["dataset-samples"] });
    },
  });
}
