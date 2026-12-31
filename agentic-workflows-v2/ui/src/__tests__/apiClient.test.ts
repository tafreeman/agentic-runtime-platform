import { describe, it, expect, vi, beforeEach } from "vitest";
import {
  exportRuns,
  exportRunTrace,
  getDatasetSampleDetail,
  getRunCheckpoints,
  getWorkflowEditor,
  getWorkflowDAG,
  listDatasetSamples,
  listEvaluationDatasets,
  listRuns,
  listRunsPage,
  listWorkflows,
  saveWorkflowEditor,
  validateWorkflowEditor,
} from "../api/client";

describe("API client", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("listWorkflows fetches /api/workflows", async () => {
    const mockResponse = { workflows: ["code_review", "fullstack_generation"] };
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(mockResponse),
    } as Response);

    const result = await listWorkflows();
    expect(result.workflows).toEqual(["code_review", "fullstack_generation"]);
    expect(fetch).toHaveBeenCalledWith("http://localhost:3000/api/workflows", undefined);
  });

  it("getWorkflowDAG fetches /api/workflows/{name}/dag", async () => {
    const mockDAG = { name: "test", description: "", nodes: [], edges: [] };
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(mockDAG),
    } as Response);

    const result = await getWorkflowDAG("test");
    expect(result.name).toBe("test");
    expect(fetch).toHaveBeenCalledWith("http://localhost:3000/api/workflows/test/dag", undefined);
  });

  it("getWorkflowEditor fetches /api/workflows/{name}/editor", async () => {
    const mockEditor = {
      name: "test",
      path: "workflows/test.yaml",
      yaml_text: "name: test\nsteps:\n  - name: draft\n    agent: writer\n",
      document: {
        name: "test",
        description: "Editable workflow",
        steps: [{ name: "draft", agent: "writer", description: "Draft copy" }],
      },
      step_count: 1,
    };
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(mockEditor),
    } as Response);

    const result = await getWorkflowEditor("test");
    expect(result.source).toContain("name: test");
    expect(result.nodes[0]?.id).toBe("draft");
    expect(fetch).toHaveBeenCalledWith("http://localhost:3000/api/workflows/test/editor", undefined);
  });

  it("listRuns fetches /api/runs with params", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: () => Promise.resolve([]),
    } as Response);

    await listRuns("code_review", 10);
    const url = (fetch as ReturnType<typeof vi.fn>).mock.calls[0]?.[0] as string;
    expect(url).toContain("workflow=code_review");
    expect(url).toContain("limit=10");
  });

  it("listEvaluationDatasets fetches /api/eval/datasets", async () => {
    const mockResponse = { repository: [], local: [] };
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(mockResponse),
    } as Response);

    const result = await listEvaluationDatasets();
    expect(result).toEqual(mockResponse);
    expect(fetch).toHaveBeenCalledWith("http://localhost:3000/api/eval/datasets", undefined);
  });

  it("listDatasetSamples encodes dataset path segments but preserves slashes", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({ samples: [], total: 0, offset: 0, limit: 20 }),
    } as Response);

    await listDatasetSamples("repo", "team alpha/demo set", 5, 10, "code_review");

    expect(fetch).toHaveBeenCalledWith(
      "http://localhost:3000/api/eval/datasets/repo/team%20alpha/demo%20set/samples?offset=5&limit=10&workflow=code_review",
      undefined
    );
  });

  it("getDatasetSampleDetail keeps workflow as a query param", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({ index: 3, sample: {}, fields: [] }),
    } as Response);

    await getDatasetSampleDetail("local", "folder/sub folder", 3, "triage");

    expect(fetch).toHaveBeenCalledWith(
      "http://localhost:3000/api/eval/datasets/local/folder/sub%20folder/samples/3?workflow=triage",
      undefined
    );
  });

  it("getRunCheckpoints omits query params by default and appends lightweight flags when provided", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: () =>
        Promise.resolve({
          run_id: "run-1",
          workflow_name: "review_flow",
          has_live_checkpoint: false,
          default_source: "run_log",
          changed_files: [],
          changed_files_notice: "",
          steps: [],
          tier_routes: [],
        }),
    } as Response);

    await getRunCheckpoints("run-1");
    expect(fetch).toHaveBeenCalledWith(
      "http://localhost:3000/api/runs/run-1/checkpoints",
      undefined
    );

    await getRunCheckpoints("run-1", {
      includeSnapshots: false,
      checkFiles: false,
    });
    expect(fetch).toHaveBeenLastCalledWith(
      "http://localhost:3000/api/runs/run-1/checkpoints?include_snapshots=false&check_files=false",
      undefined
    );
  });

  it("saveWorkflowEditor sends PUT to /api/workflows/{name}", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: () =>
        Promise.resolve({
          name: "test",
          path: "workflows/test.yaml",
          yaml_text: "name: test\nsteps: []\n",
          document: { name: "test", steps: [] },
          step_count: 0,
        }),
    } as Response);

    await saveWorkflowEditor("test", { source: "steps: []" });
    expect(fetch).toHaveBeenCalledWith("http://localhost:3000/api/workflows/test", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ yaml_text: "steps: []" }),
    });
  });

  it("validateWorkflowEditor sends POST to /api/workflows/validate", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      json: () =>
        Promise.resolve({
          valid: true,
          name: "test",
          step_count: 0,
          yaml_text: "name: test\nsteps: []\n",
        }),
    } as Response);

    await validateWorkflowEditor("test", { source: "steps: []" });
    expect(fetch).toHaveBeenCalledWith("http://localhost:3000/api/workflows/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: "steps: []", name: "test" }),
    });
  });

  it("throws on non-OK response", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: false,
      status: 404,
      text: () => Promise.resolve("Not Found"),
    } as Response);

    await expect(listWorkflows()).rejects.toThrow("API 404");
  });

  it("listRunsPage sends filter/cursor params and parses pagination headers", async () => {
    const headers = new Headers({
      "X-Next-Cursor": "Y3Vyc29yLTE=",
      "X-Total-Matched": "184",
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      headers,
      json: () => Promise.resolve([{ filename: "r1.json", run_id: "r1" }]),
    } as Response);

    const page = await listRunsPage({
      workflow: "code_review",
      status: "cancelled",
      q: "9f4a",
      since: "2026-05-01T00:00:00Z",
      cursor: "cHJldg==",
      limit: 50,
    });

    const url = (fetch as ReturnType<typeof vi.fn>).mock.calls[0]?.[0] as string;
    expect(url).toContain("workflow=code_review");
    expect(url).toContain("status=cancelled");
    expect(url).toContain("q=9f4a");
    expect(url).toContain("since=2026-05-01T00%3A00%3A00Z");
    expect(url).toContain("cursor=cHJldg%3D%3D");
    expect(page.nextCursor).toBe("Y3Vyc29yLTE=");
    expect(page.totalMatched).toBe(184);
    expect(page.items).toHaveLength(1);
  });

  it("listRunsPage sends include_total=false and returns null totalMatched when omitted", async () => {
    const headers = new Headers({
      "X-Next-Cursor": "Y3Vyc29yLTI=",
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      headers,
      json: () => Promise.resolve([{ filename: "r1.json", run_id: "r1" }]),
    } as Response);

    const page = await listRunsPage({
      workflow: "code_review",
      limit: 50,
      includeTotal: false,
    });

    const url = (fetch as ReturnType<typeof vi.fn>).mock.calls[0]?.[0] as string;
    expect(url).toContain("include_total=false");
    expect(page.nextCursor).toBe("Y3Vyc29yLTI=");
    expect(page.totalMatched).toBeNull();
    expect(page.items).toHaveLength(1);
  });

  it("exportRuns downloads filtered runs and parses truncation header", async () => {
    const headers = new Headers({
      "Content-Disposition": 'attachment; filename="runs-export.csv"',
      "X-Export-Truncated": "true",
      "X-Total-Matched": "5200",
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      headers,
      blob: () => Promise.resolve(new Blob(["run_id\nr1\n"], { type: "text/csv" })),
    } as Response);

    const res = await exportRuns("csv", { status: "failed", workflow: "code_review" });
    const url = (fetch as ReturnType<typeof vi.fn>).mock.calls[0]?.[0] as string;
    expect(url).toContain("/api/runs/export?");
    expect(url).toContain("format=csv");
    expect(url).toContain("status=failed");
    expect(res.filename).toBe("runs-export.csv");
    expect(res.truncated).toBe(true);
    expect(res.totalMatched).toBe(5200);
  });

  it("exportRunTrace requests single run trace export", async () => {
    const headers = new Headers({
      "Content-Disposition": 'attachment; filename="run-1-steps.csv"',
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      headers,
      blob: () => Promise.resolve(new Blob(["step_name\nverify\n"], { type: "text/csv" })),
    } as Response);

    const res = await exportRunTrace("run-1.json", "csv");
    expect(fetch).toHaveBeenCalledWith(
      "http://localhost:3000/api/runs/run-1.json/export?format=csv",
    );
    expect(res.filename).toBe("run-1-steps.csv");
  });

  it("exportWorkflow, duplicateWorkflow, and deleteWorkflow call expected endpoints", async () => {
    const { exportWorkflow, duplicateWorkflow, deleteWorkflow } = await import(
      "../api/client"
    );
    const headers = new Headers({
      "Content-Disposition": 'attachment; filename="code_review.yaml"',
    });
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    fetchSpy.mockResolvedValueOnce({
      ok: true,
      headers,
      blob: () => Promise.resolve(new Blob(["name: code_review\n"], { type: "application/x-yaml" })),
    } as Response);

    const exported = await exportWorkflow("code_review");
    expect(fetchSpy).toHaveBeenLastCalledWith(
      "http://localhost:3000/api/workflows/code_review/export",
    );
    expect(exported.filename).toBe("code_review.yaml");

    fetchSpy.mockResolvedValueOnce({
      ok: true,
      json: () =>
        Promise.resolve({
          name: "code_review_copy",
          path: "/tmp/code_review_copy.yaml",
          yaml_text: "name: code_review_copy\n",
          document: { name: "code_review_copy", steps: [] },
          step_count: 1,
        }),
    } as Response);

    const duplicated = await duplicateWorkflow("code_review", {
      name: "code_review_copy",
    });
    expect(duplicated.name).toBe("code_review_copy");
    expect(fetchSpy).toHaveBeenLastCalledWith(
      "http://localhost:3000/api/workflows/code_review/duplicate",
      expect.objectContaining({ method: "POST" }),
    );

    fetchSpy.mockResolvedValueOnce({
      ok: true,
      json: () => Promise.resolve({ name: "code_review_copy", deleted: true }),
    } as Response);

    const deleted = await deleteWorkflow("code_review_copy");
    expect(deleted).toEqual({ name: "code_review_copy", deleted: true });
    expect(fetchSpy).toHaveBeenLastCalledWith(
      "http://localhost:3000/api/workflows/code_review_copy",
      expect.objectContaining({ method: "DELETE" }),
    );
  });
});
