# UI architecture — Evidence Ledger

> **Scope:** `agentic-workflows-v2/ui/`  
> **Decision:** [ADR-054](adr/ADR-054-evidence-ledger-ui-and-model-packs.md)

The dashboard is the evidence and control surface for workflow execution. Its
visual system is light-first: cool-grey paper, white surfaces, ink text,
hairline structure, orange emphasis, blue focus and selection, and semantic
green and red states. Monospace is reserved for CLI text, logs, identifiers, and
machine output. Colors, type, and components are specified in the
[design-system specification](ui/evidence-ledger-design-system.md).

## Stack and boundaries

| Concern | Implementation | Boundary |
|---|---|---|
| Application | React 19 + TypeScript 7 | Components never execute runtime work directly |
| Build | Vite 8 + route-level dynamic imports | Every page is its own production chunk |
| Navigation | React Router 7 | Shareable view state lives in paths and query parameters |
| Server state | TanStack Query 5 | No second application-wide server cache |
| UI primitives | Owned shadcn/ui source + Radix, in `src/components/ui/` | Customized to Evidence Ledger, not a stock theme |
| Workflow graph | React Flow 12 (`@xyflow/react`) | Specialized canvas with semantic list equivalents |
| Styling | Tailwind 4 (`@tailwindcss/postcss`) + semantic CSS variables | Canonical `el-*` tokens; temporary `b-*` aliases |
| Live execution | WebSocket reducer | Bounded retry and history; terminal-state handoff |
| Playground | Fetch streaming over SSE | Abortable text and image input and output |
| Verification | Vitest + Playwright | Contract tests live with the Python API |

React Flow, the raw workflow-schema controls, and the virtualized log views stay
specialized because a generic card or table would lose spatial interaction,
native browser behavior, or performance.

## Bootstrap and shell

`main.tsx` creates one query client and renders `StrictMode > QueryClientProvider
> BrowserRouter > AppErrorBoundary > App`. `App` holds the skip link, the
sidebar (a five-item bottom navigation below the `md` breakpoint), the
`ConsoleHeader`, the lazy route boundary, the CLI status strip, and the toaster.
Every routed page has a Suspense fallback and the main landmark is focusable.
The light theme is the default; a near-black dark theme is an operator
preference selected with `data-theme`.

## Routing

All page modules load with `React.lazy` in `App.tsx`.

| Route | Product area |
|---|---|
| `/` | Overview |
| `/runs`, `/runs/:filename` | Run ledger and permanent evidence |
| `/live/:runId`, `/live/latest` (`/live` redirects to `/live/latest`) | Live execution |
| `/workflows`, `/workflows/:name` | Workflow registry and launch |
| `/workflows/:name/edit` | Feature-gated visual and YAML editor |
| `/datasets` | Dataset and sample evidence |
| `/evaluations` | Evaluated runs, rubric layers, comparison |
| `/models?tab=...` | Model Router: models, providers, tiers, packs, playground, hardware |
| `/settings` | Redirect to `/models?tab=providers` |

`src/pages/PrototypeLabPage.tsx` and `src/styles/prototype-lab.css` are tracked
as a design lab. `App.tsx` does not route them and no production module imports
them.

## Design tokens

`src/styles/tokens.css` is the canonical semantic layer. The `el-*` tokens carry
the Evidence Ledger values. The `b-*` names are temporary aliases that resolve
to them; they get removed once the last consumer moves to `el-*` or an owned
primitive, and they must not receive new visual semantics. Status is never
encoded by color alone. Values are in [DESIGN.md](https://github.com/tafreeman/agentic-runtime-platform/blob/main/DESIGN.md)
and the [design-system specification](ui/evidence-ledger-design-system.md); the
route-by-route history is in the [migration record](ui/evidence-ledger-migration.md).

## Data and mutation model

- Queries and invalidation use TanStack Query keys scoped to the resource.
- Transient form, selection, and stream state stays local.
- Tab, filter, and selection state is URL-backed where implemented.
- Mutations show success or error notifications and invalidate the narrowest
  affected keys.
- Lists and event streams keep their existing pagination, disclosure, or bounded
  history. The UI does not fake client-side pagination over incomplete data.
- Provider credentials are never accepted as values. Only environment-variable
  names cross the wire.

## Model Router and execution provenance

The Model Router covers provider creation and editing, safe enable and disable,
classified probes, tier chains with dry-run routing, immutable model packs,
model discovery, hardware fit, and the chat playground.

A model pack is an exact `{id, version}` reference. After higher-authority direct
or environment pins, the API resolves a pack in this order: run selection,
workflow binding, global activation, then existing settings and defaults. The
resolution lives in a `ContextVar`, so concurrent runs cannot change each
other's routing. A completed run record keeps the source, the immutable pack
snapshot, the requested override, and the model and provider resolved for every
step.

## Multimodal playground

`POST /api/chat` takes either string content or ordered text and image parts.
The UI allows up to four local image previews of at most five MiB each. Output
arrives as a typed `media` SSE event and renders only validated raster data or
HTTPS URLs. Streaming is abortable, model content renders as text, and error
bodies never expose provider credentials. The wire format and the limits the
server enforces are in
[UI API integration](ui/api-integration.md#chat-and-multimodal-wire-format).

## Type and contract discipline

Pydantic owns the wire contracts. `scripts/generate_schemas.py` writes the
checked-in JSON snapshots, and the UI generator writes the TypeScript contract
files. Chat message parts and `ChatMediaEvent` are part of the ADR-014 drift
gate. Hand-written API view types may narrow a generated schema, and the drift
tests still check the wire shape. See
[Data models](data-models-runtime.md#regenerate-typescript-contracts).

## Accessibility and performance

- A skip link targets the focusable main landmark.
- Owned Radix primitives give dialogs and sheets focus containment and Escape
  handling.
- Focus rings use the blue `--el-focus` token (at least 3:1 on every surface).
  Orange is never used for focus.
- Forms keep native labels, required state, keyboard operation, and live status
  for mutations and streams.
- The DAG has an equivalent list or table view for non-spatial use.
- Routes are lazy chunks, so graph and editor code stays out of the entry bundle.
- Live event lists, run windows, samples, and JSON views stay bounded.

## Development and verification

```powershell
npm --prefix agentic-workflows-v2/ui test -- --run
npm --prefix agentic-workflows-v2/ui run build
npm --prefix agentic-workflows-v2/ui run test:e2e
.venv\Scripts\python.exe -m pytest agentic-workflows-v2/tests -q
```

Visual acceptance viewports are 1440x900, 1280x720, 1024x768, and 390x844. For
the component inventory, see [UI components](component-inventory-ui.md).
