/**
 * Response shape checks at the fetchJSON boundary.
 *
 * `fetchJSON` casts the parsed body to the caller's type, so a server that
 * drifts from the generated contract types fails later, deep inside a view.
 * The helpers here check a body against the committed JSON Schema (embedded
 * by `npm run generate:types`) and raise a typed error that names every
 * offending path instead.
 *
 * Only the keywords our Pydantic-generated schemas use are supported: `type`,
 * `anyOf`, `enum`, `properties`, `required`, `items` and local `$ref`s into
 * `$defs`. `additionalProperties` is deliberately ignored: the server passes
 * older on-disk records through with keys the current model does not declare,
 * and the UI never reads those keys.
 */

/** A JSON Schema node, as far as this checker understands one. */
export type JsonSchema = {
  readonly type?: string;
  readonly anyOf?: readonly JsonSchema[];
  readonly enum?: readonly unknown[];
  readonly properties?: Readonly<Record<string, JsonSchema>>;
  readonly required?: readonly string[];
  readonly items?: JsonSchema;
  readonly $ref?: string;
  readonly $defs?: Readonly<Record<string, JsonSchema>>;
};

/** Raised when a response body does not have the shape its contract promises. */
export class ApiResponseShapeError extends Error {
  readonly endpoint: string;
  readonly issues: readonly string[];

  constructor(endpoint: string, issues: readonly string[]) {
    const shown = issues.slice(0, 3).join("; ");
    const more = issues.length > 3 ? ` (+${issues.length - 3} more)` : "";
    super(`Unexpected response from ${endpoint}: ${shown}${more}`);
    this.name = "ApiResponseShapeError";
    this.endpoint = endpoint;
    this.issues = issues;
  }
}

function typeOf(value: unknown): string {
  if (value === null) return "null";
  if (Array.isArray(value)) return "array";
  return typeof value;
}

function matchesType(value: unknown, type: string): boolean {
  switch (type) {
    case "integer":
      return Number.isInteger(value);
    case "number":
      return typeof value === "number" && Number.isFinite(value);
    case "object":
      return typeOf(value) === "object";
    default:
      return typeOf(value) === type;
  }
}

function describeOption(schema: JsonSchema): string {
  if (schema.type) return schema.type;
  if (schema.enum) return schema.enum.map((v) => JSON.stringify(v)).join(" | ");
  return "value";
}

function joinPath(path: string, key: string | number): string {
  if (typeof key === "number") return `${path}[${key}]`;
  return path ? `${path}.${key}` : key;
}

function check(
  value: unknown,
  schema: JsonSchema,
  root: JsonSchema,
  path: string,
  issues: string[],
): void {
  const where = path || "(root)";
  if (schema.$ref) {
    const name = schema.$ref.replace(/^#\/\$defs\//, "");
    const target = root.$defs?.[name];
    if (!target) {
      issues.push(`${where}: unknown schema reference ${schema.$ref}`);
      return;
    }
    check(value, target, root, path, issues);
    return;
  }
  if (schema.anyOf) {
    const fits = schema.anyOf.some((option) => {
      const inner: string[] = [];
      check(value, option, root, path, inner);
      return inner.length === 0;
    });
    if (!fits) {
      const options = schema.anyOf.map(describeOption).join(" | ");
      issues.push(`${where}: expected one of ${options}, got ${typeOf(value)}`);
    }
    return;
  }
  if (schema.enum && !schema.enum.includes(value)) {
    issues.push(
      `${where}: expected one of ${describeOption({ enum: schema.enum })}, got ${JSON.stringify(value)}`,
    );
    return;
  }
  if (schema.type && !matchesType(value, schema.type)) {
    issues.push(`${where}: expected ${schema.type}, got ${typeOf(value)}`);
    return;
  }
  if (Array.isArray(value) && schema.items) {
    value.forEach((item, index) =>
      check(item, schema.items as JsonSchema, root, joinPath(path, index), issues),
    );
  }
  if (typeOf(value) === "object") {
    const record = value as Record<string, unknown>;
    for (const name of schema.required ?? []) {
      if (!(name in record)) {
        issues.push(`${joinPath(path, name)}: required field is missing`);
      }
    }
    for (const [name, propSchema] of Object.entries(schema.properties ?? {})) {
      if (name in record) {
        check(record[name], propSchema, root, joinPath(path, name), issues);
      }
    }
  }
}

/**
 * Check `value` against `schema`; returns one message per mismatch.
 * `path` prefixes each message, e.g. `steps[2]` for one element of a list.
 */
export function validateSchema(
  value: unknown,
  schema: JsonSchema,
  path = "",
): string[] {
  const issues: string[] = [];
  check(value, schema, schema, path, issues);
  return issues;
}

/** Throw an {@link ApiResponseShapeError} when `issues` is not empty. */
export function assertShape(endpoint: string, issues: readonly string[]): void {
  if (issues.length > 0) {
    throw new ApiResponseShapeError(endpoint, issues);
  }
}
