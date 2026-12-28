# UI component inventory — Evidence Ledger

**Source:** `agentic-workflows-v2/ui/src/`  
**System:** [Evidence Ledger](ui/evidence-ledger-design-system.md)

This page lists the production components of the dashboard and what each one is
responsible for, so you can find the right one before you add another. A
component gets its own specialized version when a generic one would lose semantic
fidelity, accessibility, or performance. For the stack and the routes, see
[UI architecture](architecture-ui.md).

## Application and layout

| Component | Responsibility |
|---|---|
| `App` | Lazy routes, Suspense, skip link, responsive shell, redirect, toaster |
| `AppErrorBoundary` | Last-resort render failure with safe recovery |
| `Sidebar` | Desktop evidence index and mobile bottom navigation |
| `ConsoleHeader` | Current section and path, health and search affordances |
| `CliStrip` | Copyable `agentic` command for the current view, hidden where none exists |
| `BTopBar` | Compact breadcrumb and action band kept as a specialized route header |

`BTopBar`, CLI text, and identifiers stay monospace because they show machine
paths or commands. They use the canonical colors and spacing, and they define no
separate theme.

## Routed pages

| Page | Capability |
|---|---|
| `DashboardPage` | Aggregate health, recent evidence, first-run guidance |
| `RunsPage` | Bounded run ledger, filters, live tail, keyboard inspector |
| `RunDetailPage` | Permanent run evidence, DAG, I/O, evaluation, replay |
| `LivePage` | WebSocket execution, transport state, bounded event and output views |
| `WorkflowsPage` | Searchable workflow registry |
| `WorkflowDetailPage` | DAG, schema inputs, routing, runtime, and evaluation launch |
| `WorkflowEditorPage` | Visual and YAML round trip, validation, diff, explicit save |
| `DatasetsPage` | Source, dataset, and sample browsing; run deep link |
| `EvaluationsPage` | Scores, rubrics, judge and gate results, replay comparison |
| `ModelFinderPage` | URL-backed Model Router workspace |
| `PlaygroundPage` | Chat test for one model |
| `SettingsPage` | Provider endpoints, live probe, and hardware override |
| `NotFoundPage` | Unknown-route recovery |

`PrototypeLabPage` is not imported by production code.

## Model Router, Playground, and Settings

| Component | Behavior |
|---|---|
| `ModelFinderPage` | Models, Tiers, and Packs tabs |
| `SettingsPage` | Providers and Hardware tabs |
| `ProviderPanel` | Create and edit, env-name credential reference, toggle, probe, guarded delete |
| `TierBoard` | Reorder and reset chains, model capability metadata, dry-run explanation |
| `ModelPacksPanel` | Create, version, validate, activate, duplicate, import, export, archive, bind |
| `ChatPlaygroundPanel` | Abortable SSE chat with text and image input and output |
| `ProviderProbeList` | Status cards for all providers plus a searchable, collapsed live model catalog |
| finder and hardware panels | Live discovery, filters, recommendations, operator override |

## Runs and launch

| Component | Responsibility |
|---|---|
| `RunConfigForm` | Schema inputs, media, runtime, exact pack, direct model, eval and batch |
| `RunList` | Reusable bounded run rows |
| `RunDetailPanel` | Evidence tabs plus recorded routing provenance |
| `JsonViewer` | Bounded, escaped structured data |
| `DurationDisplay` | Human-readable timing |

`RunConfigForm` uses native file and select controls where native form semantics
matter, and those controls share the tokens and the visible focus rules of the
owned inputs.

## DAG, live, evaluation, and data

- DAG components use React Flow for pan, zoom, nodes, edges, mini maps, and live
  status. Their list equivalents and inspectors are semantic HTML.
- Live components reduce WebSocket events, show transport and workflow state,
  bound history, and handle reconnects and out-of-order events.
- Evaluation components render scorelines, rubric layers, gate failures, and
  judge-skip status without inventing confidence.
- Dataset components keep server paging, source provenance, compatibility
  checks, and sample-to-run links.

`components/common/` and `components/states/` hold shared helpers for
scorelines, empty, loading, and error states, code and JSON evidence, and
compact route headers. New generic interaction behavior should use an owned
primitive instead of another helper.

## Shared Evidence Ledger pieces (`components/el/`)

| File | Responsibility |
|---|---|
| `LiveStatus.tsx` | Announces status changes to screen readers |
| `keyboardGuards.ts` | Stops shortcuts from firing while someone types in a field |
| `ReRunSheet.tsx` | Confirms a re-run from one step |
| `ApprovalGate.tsx` | Shows a pending approval with approve and deny buttons |
| `Button.tsx`, `status.ts` | Button and status words that the two components above use |

The live run page imports `ApprovalGate` to approve or deny a waiting tool call
when the server's approval queue is on (see
[Known limitations section 4.3](KNOWN_LIMITATIONS.md#43-dashboard-approval-queue-is-opt-in-in-process-and-shares-run-level-authorization)).
No routed page uses `ReRunSheet` yet.

## Primitives, icons, and styling

- **shadcn/ui primitives.** The committed source in `src/components/ui/` is
  owned by this repo and may be changed locally. Radix supplies the behavior,
  while the repo owns appearance and composition, and the
  [design-system specification](ui/evidence-ledger-design-system.md) lists the
  customizations.
- **Icons and feedback.** Lucide supplies tree-shaken icons, which do not replace
  text for primary actions, and icon-only controls have accessible names. Sonner
  is the one policy for transient mutation notices, and persistent errors stay in
  the page near their cause.
- **Styling.** `styles/tokens.css` holds the semantic values.
  `styles/globals.css` holds typography, the page canvas, focus, and base
  behavior, and its `@theme` block bridges the tokens to Tailwind v4
  utilities. Route and component CSS is for graph and layout mechanics only, and
  new code should use `el-*` or shadcn semantic classes.

Component tests live in `ui/src/__tests__/`, and the browser tests that cover
flows across several routes live in `ui/e2e/`.
