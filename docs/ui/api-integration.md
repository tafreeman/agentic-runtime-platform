# UI API integration

**Client:** `agentic-workflows-v2/ui/src/api/client.ts`  
**Types:** `ui/src/api/types.ts` plus `*.generated.ts`

The browser calls only `/api` paths on the same origin. `requestJson` owns
status handling, JSON decoding, and safe errors. TanStack Query owns cache and
invalidation; components do not maintain a second copy of server state.

## Cache policy

The application query client uses a ten-second stale window, one retry, and no
refetch on window focus. Feature hooks can override polling only where live
state requires it. Mutations invalidate the narrow resource keys they change.
SSE chat uses fetch directly so it can keep one `AbortController`; live workflow
execution uses the WebSocket hook and bounded reducer.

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

`GET /api/settings/providers` returns provider records, supported provider
types, and providers configured by deployment environment. `PUT` replaces the
validated collection. Provider records hold an optional environment-variable
name, never a credential value.

`POST /api/settings/providers/{provider_id}/probe` probes only the saved,
enabled provider. Explicit base URLs are restricted to HTTP(S) and reject
embedded credentials. Ollama uses its tags endpoint; compatible providers use
their model-list endpoint with the saved env-name credential if required.
Redirects are disabled, timeouts are bounded, and the response exposes only a
classified status, message, latency, model count, and timestamp.

## Model packs

Model packs are instance-scoped settings records. Each update appends a
version, and all references are exact `{id, version}` values. The routes are
listed in [Runtime API contracts](../api-contracts-runtime.md#models-chat-and-settings).
Specifics the list does not show:

- `POST` creates version 1 from the effective, default, or an explicit policy;
  `PUT` appends an immutable version; `duplicate` creates a new stable id at v1.
- The routes that act on one version take `?version=N`: `validate`,
  `activate`, binding `PUT`, `dependencies`, `archive`, and `export`.
- `archive` runs only after the dependency guard, and `import` always creates a
  new pack.

The workflow run request accepts `model_pack?: ModelPackRef`. The server
resolves the requested/workflow/global pack, enters an execution-context-local
routing scope, and records source, snapshot, direct override, and resolved
step models/providers in `run.extra.routing`. The UI reads that recorded data;
it never recomputes historical provenance from current settings.

## Chat and multimodal wire format

`ChatMessage.content` is backward-compatible:

```ts
type ChatContentPart =
  | { type: "text"; text: string }
  | { type: "image"; mime_type: RasterMime; data_url: string; alt?: string };

type ChatMessage = {
  role: "user" | "assistant" | "system";
  content: string | ChatContentPart[];
};
```

The request validator accepts 1–12 ordered parts, PNG/JPEG/WebP/GIF data URLs,
and at most five decoded MiB per image. Remote image input and SVG are rejected.
The route converts parts to the installed LangChain provider block format.

SSE frames are discriminated JSON objects:

```text
route  { type, requested_tier, model }
token  { type, delta }
media  { type, mime_type, url, alt? }
done   { type, model }
error  { type, category, message }
```

The request is an overload: `{model, messages, temperature?}` targets one
provider/model exactly, while `{tier, messages, temperature?}` delegates model
selection to the configured tier router. Supplying both selectors or neither
returns `422`. Tier requests emit `route` before output so clients can record
the actual provider/model selected.

`media` accepts only an explicit safe raster MIME and a validated raster data
URL or HTTPS URL. Unsafe provider blocks are ignored. The UI parses complete
SSE frames, appends text/media to the active assistant message, announces
status changes, and aborts fetch when Stop is selected or the component
unmounts.

## Generated contracts and drift

Python Pydantic models own the wire format. To regenerate the schemas and
TypeScript after a contract change, follow
[Regenerate TypeScript contracts](../data-models-runtime.md#regenerate-typescript-contracts).

The snapshots cover workflow and step events, DAG, editor, input, and run
shapes, the two chat request constructors, and every chat stream event
(including `ChatRouteEvent` and `ChatMediaEvent`). Generated files are
committed so drift shows up in review.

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
