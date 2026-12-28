# Evidence Ledger migration record

**Status:** Complete  
**Authority:** [Evidence Ledger design system](evidence-ledger-design-system.md)

This record is the capability-preservation matrix for the production UI
rewrite: what each route did, what the rewrite had to keep, and what it
deliberately left out. Current stack and routes are in
[UI architecture](../architecture-ui.md).

## Architecture decision gate

The rewrite kept React, Vite, React Router, TanStack Query, Tailwind, React Flow,
Vitest, and Playwright. They already cover ARP's streaming, canvas, caching,
deep-link, testing, and Windows workflows, and replacing any of them would add
migration risk without a product benefit. The owned component foundation is
shadcn/ui on Radix; only the primitives in use are committed under
`ui/src/components/ui`, customized to Evidence Ledger. See
[ADR-054](../adr/ADR-054-evidence-ledger-ui-and-model-packs.md).

The rewrite did not combine with a Tailwind upgrade. It ran on Tailwind 3 (per
ADR-054); the UI has since moved to Tailwind 4 (`ui/package.json`).

Route-level lazy loading replaced the single application chunk. Server state
stays in TanStack Query, and local interaction state stays local or URL-backed.
React Flow remains the DAG implementation and gained Evidence Ledger styling
and a semantic list equivalent. Every consumer uses `el-*`
tokens, so the legacy `b-*` aliases are gone.

## Route and capability matrix

| Route/surface | Current behavior confirmed in code | Preserve | Refine | New contract needed | Explicitly excluded | Verification |
|---|---|---|---|---|---|---|
| `/` Overview | Real run summary, recent runs, agents/models, workflow access, filtering, partial errors, first-run guidance | All live metrics, deep links, health, shortcuts | Evidence scoreline, recent-run ledger, attention rail, freshness | None; unbacked cost/latency trends remain absent | Fake executive copy, decorative charts, KPI-card mosaic | Dashboard unit states; desktop/mobile browser journey |
| `/runs` | 50-row disclosed window, summary, status/workflow/text filters, live tail, j/k/Enter/Escape, inspector, CLI parity | Existing window truth, keyboard flow, stale retry, identifiers | Sortable warm-paper ledger, URL filters, responsive sheet inspector | Server cursor pagination and export are deferred until a bounded contract exists | Client-only pagination, fabricated columns, bulk deletion | Runs unit/keyboard tests; filter-to-detail journey |
| `/runs/:filename` | Metadata, DAG, step selection, I/O, YAML, evaluation layers, replay safety, CLI parity | Full evidence and replay guard | Evidence tabs, provenance strip, synchronized selected step, bounded viewers | Add recorded routing-pack snapshot to run provenance | Editing completed evidence; unsafe replay; invented reasoning | Run-detail unit and browser replay tests |
| `/live/:runId`, `/live/latest` | Bounded-retry WebSocket, DAG state, events, tokens, output, evaluation, latest-run gate, in-process stop control | Transport behavior, terminal deep link, no-run state | Separate transport/workflow state, follow-live control, event filters, bounded log, responsive inspector | `POST /api/runs/{run_id}/cancel` cooperative cancellation contract | Fake pause/resume, unbounded events, forced selection changes | Stream/reconnect/cancel unit and Playwright tests |
| `/workflows` | Registered workflows, search, latest run, deep links, empty/error states, `/` shortcut | All discovery and navigation behavior | Ledger rows, validation/default-pack status where real, URL search | Default-pack binding is supplied by model-pack settings | Fake tags/descriptions, YAML editing on index, DAG card grid | Workflows unit tests; browser search/open |
| `/workflows/:name` | DAG, schema-driven inputs/media, runtime profile, evaluation datasets/batch, model override, history, run launch | All input types, safety limits, dataset deep link, live navigation | Inputs/Routing/Runtime/Evaluation disclosure, routing preview, pack selection | Run request accepts pack reference; pack resolution endpoint | Silent pack application, raw media persistence, unbounded fan-out, fake cost | Run-config and workflow-run tests; pack launch journey |
| `/workflows/:name/edit` | Feature gate, visual/YAML modes, dirty protection, validation/save, node/edge inspectors, catalogs, query invalidation | Round trip, explicit save, read-only state, all node fields | Evidence canvas/inspector, pack binding, problems drawer, keyboard-accessible graph alternative | Workflow pack binding uses instance-scoped pack API | Multiplayer, browser Python, IDE/file explorer, implicit repository writes | Editor unit tests; validate/save/reload browser journey |
| `/datasets` | Repository/local sources, paged samples, field/meta detail, compatibility preview, sample-to-run link | Paging, typed state handling, deep link | Three-level evidence workspace, URL selection, clearer provenance | Existing dataset contracts only; registration/refresh stays absent | Dataframe editor, silent large downloads, false cache/validity claims | Dataset unit and Playwright journey |
| `/evaluations` | Evaluated-run scorecard, distributions, workflow pass rate, rubric detail, rerun evaluation, ephemeral comparison | Scores, judge/gate truth, comparison, invalidation | Runs/Comparisons/Rubrics tabs, provenance, URL filters, inspector detail | No persisted comparison/benchmark history currently exists | Fake history, incomparable rankings, unsupported confidence, hidden judge skip | Evaluation unit and comparison browser tests |
| `/models` | Finder, hardware, live probe/catalog, playground, recommendations | Catalog, search, hardware override, probe and chat behavior | Model Router tabs: Models, Tiers, Packs; Playground at `/playground`; Providers and Hardware at `/settings` | Provider edit/probe and versioned model-pack APIs | Secrets, billing/signup, unsupported pricing/quality claims | Model Router unit tests; provider/tier/pack journeys |
| `/settings` | Provider and tier panels | Provider and hardware setup in one place; tiers moved to Model Router | Settings tabs: Providers, Hardware; `/models?tab=providers` redirects here | None | Secrets | Settings unit tests and browser journey |
| unknown routes/states | App error boundary, not-found, page-local loading/empty/error states | Safe next action and retry | One consistent Evidence Ledger state family | None | Browser alerts/confirms | State component tests; unknown-route browser check |
| `/prototypes` | Three mock-only visual concepts outside the app shell | Design evidence in documentation | Remove from production routing after migration | None | Mock metrics in production bundle | Build route audit; source import audit |

## Contract gap classification

### Required in this rewrite

- Immutable, named, versioned model packs with validation, duplication,
  activation, workflow binding, archival, import/export, and dependency views.
- Optional run pack selection and workflow-bound/global resolution while
  preserving environment-pin precedence and direct-model override priority.
- Per-run immutable pack snapshot and resolved model/provider provenance.
- Provider edit through the existing full-replacement settings contract and a
  focused provider probe result with timestamp, latency, model count, and
  classified failure.

### Deliberately not claimed

- Cursor pagination or server export for runs.
- Pause/resume controls or multi-worker distributed run cancellation.
- Persisted evaluation comparison history.
- Dataset registration/import/refresh.
- Cost estimates, pricing enforcement, or statistically supported trends.
- Secret storage or provider account management.

These items need independent backend, authorization, retention, or data-quality
decisions. The browser does not approximate them.
