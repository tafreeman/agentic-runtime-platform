import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { getRunDetail } from "../api/client";
import { ApiResponseShapeError, validateSchema } from "../api/responseShape";
import { stepResultSchema } from "../api/step_result.schema.generated";

function mockJson(body: unknown) {
  vi.spyOn(globalThis, "fetch").mockResolvedValue({
    ok: true,
    json: () => Promise.resolve(body),
  } as Response);
}

function step(overrides: Record<string, unknown> = {}) {
  return {
    step_name: "draft",
    status: "success",
    agent_role: "writer",
    tier: 2,
    model_used: "ollama:qwen3:8b",
    duration_ms: 12.5,
    retry_count: 0,
    tokens_used: null,
    input: { topic: "x" },
    output: { text: "y" },
    error: null,
    error_type: null,
    start_time: "2026-12-14T06:00:00Z",
    end_time: "2026-12-14T06:00:01Z",
    metadata: null,
    ...overrides,
  };
}

function run(overrides: Record<string, unknown> = {}) {
  return {
    run_id: "r1",
    workflow_name: "code_review",
    status: "success",
    success_rate: 1,
    total_duration_ms: 10,
    step_count: 1,
    failed_step_count: 0,
    start_time: "2026-12-14T06:00:00Z",
    end_time: "2026-12-14T06:00:01Z",
    steps: [step()],
    ...overrides,
  };
}

async function shapeError(body: unknown): Promise<ApiResponseShapeError> {
  mockJson(body);
  const error = await getRunDetail("run.json").catch((e: unknown) => e);
  expect(error).toBeInstanceOf(ApiResponseShapeError);
  return error as ApiResponseShapeError;
}

describe("getRunDetail response shape check", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("returns a run whose steps match the StepResultRecord schema", async () => {
    mockJson(run());
    const detail = await getRunDetail("run.json");
    expect(detail.steps[0]?.step_name).toBe("draft");
  });

  it("tolerates step keys the schema does not declare", async () => {
    // The server returns older on-disk steps unvalidated, extra keys included.
    mockJson(run({ steps: [step({ legacy_field: true })] }));
    await expect(getRunDetail("run.json")).resolves.toBeDefined();
  });

  it("tolerates a legacy step that predates the input/output wire names", async () => {
    // GET /runs/{filename} returns such steps raw when StepResultRecord
    // validation fails, rather than failing the whole response.
    const { input: _i, output: _o, ...legacy } = step();
    mockJson(run({ steps: [{ ...legacy, input_data: {}, output_data: {} }] }));
    await expect(getRunDetail("run.json")).resolves.toBeDefined();
  });

  it("rejects a body that is not an object", async () => {
    const error = await shapeError(["not", "a", "run"]);
    expect(error.endpoint).toBe("GET /api/runs/{filename}");
    expect(error.issues).toEqual(["(root): expected object, got array"]);
  });

  it("rejects a run whose steps are not an array", async () => {
    const error = await shapeError(run({ steps: { draft: step() } }));
    expect(error.issues).toEqual(["steps: expected array, got object"]);
  });

  it("rejects a step with a wrongly typed field and names its path", async () => {
    const error = await shapeError(run({ steps: [step(), step({ status: 3 })] }));
    expect(error.issues).toEqual(["steps[1].status: expected string, got number"]);
    expect(error.message).toContain("steps[1].status");
  });

  it("rejects a step that lacks a required field", async () => {
    const { step_name: _omit, ...withoutName } = step();
    const error = await shapeError(run({ steps: [withoutName] }));
    expect(error.issues).toEqual(["steps[0].step_name: required field is missing"]);
  });

  it("rejects a nullable field holding the wrong type", async () => {
    const error = await shapeError(run({ steps: [step({ tier: "two" })] }));
    expect(error.issues).toEqual([
      "steps[0].tier: expected one of integer | null, got string",
    ]);
  });
});

describe("validateSchema", () => {
  it("treats a whole number as an integer and a fraction as not", () => {
    const schema = { type: "integer" } as const;
    expect(validateSchema(3, schema)).toEqual([]);
    expect(validateSchema(3.5, schema)).toEqual(["(root): expected integer, got number"]);
  });

  it("checks array items and enums", () => {
    const schema = { type: "array", items: { enum: ["a", "b"] } } as const;
    expect(validateSchema(["a", "b"], schema)).toEqual([]);
    expect(validateSchema(["a", "c"], schema)).toEqual([
      '[1]: expected one of "a" | "b", got "c"',
    ]);
  });

  it("resolves local $defs references", () => {
    const schema = {
      $defs: { Name: { type: "string" } },
      type: "object",
      properties: { name: { $ref: "#/$defs/Name" } },
    } as const;
    expect(validateSchema({ name: 1 }, schema)).toEqual([
      "name: expected string, got number",
    ]);
  });
});

describe("step_result.schema.generated.ts", () => {
  it("matches the committed step_result schema", () => {
    const committed = JSON.parse(
      readFileSync(
        // vitest runs from ui/; jsdom gives import.meta.url an http: scheme.
        resolve(process.cwd(), "../tests/schemas/step_result.schema.json"),
        "utf8",
      ),
    ) as { properties: Record<string, Record<string, unknown>>; required: string[]; type: string };
    expect(stepResultSchema.type).toBe(committed.type);
    expect([...stepResultSchema.required].sort()).toEqual([...committed.required].sort());
    expect(Object.keys(stepResultSchema.properties).sort()).toEqual(
      Object.keys(committed.properties).sort(),
    );
    for (const [name, prop] of Object.entries(committed.properties)) {
      const { title: _t, default: _d, description: _s, ...shape } = prop;
      expect(stepResultSchema.properties[name as keyof typeof stepResultSchema.properties]).toEqual(shape);
    }
  });
});
