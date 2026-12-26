# UI API integration

**Client:** `agentic-workflows-v2/ui/src/api/client.ts`  
**Types:** `ui/src/api/types.ts` plus `*.generated.ts`

The browser calls only `/api` paths on the same origin. `fetchJSON` owns status
handling, JSON decoding, and errors, and TanStack Query owns the cache and
its invalidation, so components do not maintain a second copy of server state.

## Cache policy

The application query client uses a ten-second stale window, one retry, and no
refetch on window focus. Feature hooks can override polling only where live
state requires it, and mutations invalidate the narrow resource keys that they
change. SSE chat uses fetch directly so it can keep one `AbortController`, while
live workflow execution uses the WebSocket hook and a bounded reducer.

## Core resources

| UI function/family | HTTP resource | Notes |
|---|---|---|
| workflow list/DAG/editor | `/api/workflows...` | Registry, graph, document, validation/save |
| `runWorkflow` | `POST /api/run` | Optional exact `model_pack` and direct `model_override` |
| run list/detail/replay | `/api/runs...` | Permanent evidence and guarded replay |
| evaluation/datasets | `/api/eval...` | Scores, comparison, dataset paging/sample detail |
| model probe | `/api/models/probe` | Live availability/catalog; no fake discovery |
| hardware | `/api/model-finder/profile...` | Detection, recommendations, and operator override |
| provider settings | `/api/settings/providers` | Full-replacement settings document |
| tier settings | `/api/settings/tiers` | Ordered model overrides and capabilities |
| model packs | `/api/settings/model-packs...` | Immutable lifecycle and bindings |
| chat | `POST /api/chat` | Explicit-model or tier-routed abortable SSE text/media stream |

## Providers

`GET /api/settings/providers` returns provider records, the supported provider
types, and the providers configured by the deployment environment. `PUT`
replaces the validated collection. A provider record holds an optional
environment-variable name, never a credential value.

`POST /api/settings/providers/{provider_id}/probe` probes only the saved, enabled
provider. Explicit base URLs are restricted to HTTP(S) and reject embedded
credentials. Ollama uses its tags endpoint, and compatible providers use their
model-list endpoint with the credential read from the environment variable named
on the saved provider record, if one is required. Redirects are disabled,
timeouts are bounded, and the response exposes only a classified status, a
message, the latency, a model count, and a timestamp.

## Model packs

Model packs are instance-scoped settings records. Each update appends a version,
and all references are exact `{id, version}` values. The
[Runtime API contracts](../api-contracts-runtime.md#models-chat-and-settings)
page lists the routes. These specifics do not appear in that list:

- `POST` creates version 1 from the effective, default, or an explicit policy;
  `PUT` appends an immutable version; `duplicate` creates a new stable id at v1.
- The routes that act on one version take `?version=N`: `validate`,
  `activate`, binding `PUT`, `dependencies`, `archive`, and `export`.
- `archive` runs only after the dependency guard, and `import` always creates a
  new pack.

The workflow run request accepts `model_pack?: ModelPackRef`. The server resolves
the requested, workflow, or global pack, enters an execution-context-local
routing scope, and records the source, the snapshot, the direct override, and the
resolved step models and providers in `run.extra.routing`. The UI reads that
recorded data, and it never recomputes historical provenance from current
settings.

## Chat and multimodal wire format

`ChatMessage.content` is backward-compatible, so a plain string is still valid:

```ts
type ChatContentPart =
  | { type: "text"; text: string }
  | { type: "image_url"; url: string; detail?: "auto" | "low" | "high" };

type ChatMessage = {
  role: "user" | "assistant" | "system";
  content: string | ChatContentPart[];
};
```

The `url` of an image part is a base64 data URL. The request validator accepts
1–12 ordered parts, PNG/JPEG/WebP/GIF data URLs, and at most five decoded MiB per
image. Remote image input and SVG are
rejected. The route then converts the parts to the block format of the installed
LangChain provider.

SSE frames are discriminated JSON objects:

```text
route  { type, requested_tier, model }
token  { type, delta }
media  { type, mime_type, url, alt? }
done   { type, model }
error  { type, category, message }
```

The request is an overload. `{model, messages, temperature?}` targets one
provider and model exactly, while `{tier, messages, temperature?}` delegates the
model selection to the configured tier router. Supplying both selectors or
neither returns `422`. Tier requests emit `route` before any output, so clients
can record the provider and model that were actually selected.

The `media` event accepts only an explicit safe raster MIME type and a validated
raster data URL or HTTPS URL, and unsafe provider blocks are ignored. The UI
parses complete SSE frames, appends text and media to the active assistant
message, and announces status changes. It aborts the fetch when you select Stop
or when the component unmounts.

## Generated contracts and drift

Python Pydantic models own the wire format. After a contract change, follow
[Regenerate TypeScript contracts](../data-models-runtime.md#regenerate-typescript-contracts)
to regenerate the schemas and the TypeScript.

The snapshots cover workflow and step events, the DAG, editor, input, and run
shapes, the two chat request constructors, and every chat stream event,
including `ChatRouteEvent` and `ChatMediaEvent`. The generated files are
committed, so drift shows up in review.

## Error, security, and privacy rules

- Render API/model/dataset/YAML/JSON content as escaped text; never use unsafe
  HTML insertion.
- Preserve structured HTTP status and classified stream errors without echoing
  request headers, secret values, or provider response bodies.
- Disable or omit controls without a backend mutation contract.
- Validate media type and size on the server even when the browser has already
  checked them.
- Never treat hidden controls as authorization; API middleware remains the
  mutation boundary.
