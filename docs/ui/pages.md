# Evidence Ledger page guide

Use this guide to see what each page of the production UI does. All pages share
the responsive Evidence Ledger application shell, the paper-theme design tokens,
the route Suspense state, and the focus rules. They also share semantic status
treatment, and they offer CLI parity where an equivalent command exists.

## Dashboard — `/`

The landing page summarizes real run and runtime data, recent evidence,
available workflows, and first-run guidance. Its filters and links navigate to
the underlying evidence instead of presenting decorative metrics. If part of the
API fails, the available sections remain on screen and offer a retry or the
safest next step.

## Runs — `/runs`

The run ledger discloses its bounded server window and supports status,
workflow, and text filters. Press `j`/`k` to move the selection, Enter to open
the inspector, and Escape to close it. The inspector links to the permanent run
detail. Live tail keeps its existing visibility and retry
safeguards, and the page does not imply that you have the complete history when
only a window is loaded.

Tick rows to act on several runs at once, or use the header box for every loaded
row. **Cancel selected** stops the active ones, and **Delete selected** asks
first, then removes the saved files for good and leaves active runs alone. With
exactly two ticked you can compare them.

## Run detail — `/runs/:filename`

The permanent run evidence includes metadata, workflow structure, step input and
output, YAML/JSON evidence, evaluation layers, and guarded replay. A routing
provenance section shows:

- selection source (`run`, `workflow`, `global`, or defaults);
- requested direct model override;
- exact model-pack identity/version and immutable snapshot;
- resolved step model and provider.

A failed run also offers **Re-run from** the failed step. A sheet first lists the
output that is kept, the steps that run again, and their models. The button is
disabled, with the reason beside it, when the server holds no checkpoint for the
run, for example after a restart.

**Add to dataset** saves the run's inputs and output as an evaluation example.
Check or edit both, then pick a dataset you made here or name a new one. The
files go in `datasets/<tenant>/`, and the golden files committed there are never
offered.

The page displays recorded evidence as untrusted text, and the evidence is never
editable.

## Live execution — `/live/:runId` and `/live/latest`

The live page connects to the run WebSocket, reduces duplicate and out-of-order
events, bounds the event history, and distinguishes transport state from
workflow state. A terminal run links to its permanent detail page.

**Stop run** in the top bar ends an active run through
`POST /api/runs/{run_id}/cancel`. The run is saved as cancelled, with the output
of every finished step, and it is not evaluated. A LangGraph step runs on a
worker thread that the server can't interrupt, so a model call in progress still
finishes in the background, but no further tool call runs. There is no pause
control, because the backend can't pause a run. A failed run resumes from its
detail page.

With `AGENTIC_APPROVAL_QUEUE=1` on the server, the page also shows each tool call
that waits for approval, with its arguments and deadline, and buttons to approve
or deny it. The waiting call blocks its own step only.

## Workflows — `/workflows`

The workflow registry searches the real registered workflows and links to their
launch and detail pages. Descriptions, latest-run state, and model-pack status
appear only when an API provides them. Empty and error states offer a retry or
first-run navigation.

**New workflow** starts from a template or from YAML that you paste or drop in.
Each row's menu exports the definition as YAML, copies it under a new name, or
deletes it. Deleting asks you to type the name, removes the file, and keeps the
saved runs.

## Workflow launch — `/workflows/:name`

This page combines the workflow graph (DAG), schema-driven inputs, the runtime
profile, model routing, and optional evaluation or batch configuration. The
input types include text, numbers, objects, enums, and bounded file or
media data URLs. The server
checks the runtime profile you pick but does not apply it yet, so choosing
`docker` does not isolate the run. Advanced routing supports these choices:

1. automatic workflow/global/default policy;
2. an exact immutable model-pack version for the run;
3. an optional direct model override, which has higher precedence.

Repository, local, or evaluation-set data can supply a bounded sample selection
with multiple runs per record. After a successful launch, the application
navigates to the live execution page.

## Workflow editor — `/workflows/:name/edit`

When the build-time workflow-builder flag is enabled (on in `npm run dev`; a
production build needs `VITE_AGENTIC_ENABLE_WORKFLOW_BUILDER=1`), visual and YAML modes share one document.
The editor provides validation, node and edge inspection, explicit save,
protection for unsaved changes, and query invalidation after changes. The visual
graph retains React Flow along with a keyboard-accessible semantic alternative.
Saving is disabled when the server marks the workflow read-only.

## Datasets — `/datasets`

In this three-level workspace you select a source and dataset, page through
sample summaries, and inspect the selected sample with its metadata.
Compatibility checks are explicit. “Run with sample” creates a deep link to the
workflow configuration page, so it does not start work silently.

## Evaluations — `/evaluations`

The Evaluations page presents backed run scores, workflow pass rates, rubric
layers, gate failures, expected-output presence, and explicit reasons for a
skipped judge. Below them, one search box filters every loaded run, and you pick
a run to re-evaluate or two runs to compare. A comparison remains ephemeral,
because no persistence contract exists for it.

## Model Router — `/models`

The `tab` query parameter selects which stable workspace you see:

| `tab` | Surface |
|---|---|
| `finder` (default) | Catalog discovery, availability, search, filters |
| `tiers` | Ordered fallbacks, capability metadata, dry-run route |
| `packs` | Immutable named routing policy lifecycle |

The finder ranks local models by how well they fit this machine, and one line
shows the detected hardware with a link to change it in Settings.

### Tiers

You can reorder models with pointer or keyboard controls, reset them to the
defaults, and edit the known capability metadata. A dry run selects a tier or
capability and explains the effective candidate chain and winner without invoking
a provider.

### Model packs

You can create version 1 from the effective routing, the built-in defaults, or an
explicit policy, and each edit saves a new immutable version. A version can be
validated, activated globally, duplicated, exported or imported, and bound to or
unbound from a workflow. Archiving requires dependency disclosure and
confirmation, and archived versions remain available to historical run
provenance.

## Playground — `/playground`

`?model=<id>` selects the model to test. The playground uses the real
`POST /api/chat` SSE endpoint, and a message can contain ordered text and local
image parts. You can preview and remove up to four images before sending, and image output renders alongside text when the backend
validates it. Stop aborts the current request, while Clear resets only the
conversation. The image limits and the wire format are in
[UI API integration](api-integration.md#chat-and-multimodal-wire-format).

## Settings — `/settings`

Settings holds setup that you do once per environment, in two tabs. The old
`/models?tab=providers`, `?tab=hardware`, and `?tab=playground` links redirect to
the matching page.

### Providers

You can create or edit a provider with a stable identifier, a provider type, an
HTTP(S) base URL, and an optional environment-variable **name**. Secret values
are never accepted or returned. You can probe, disable, re-enable, and
delete a provider with explicit confirmation. Probe results include the
classified outcome, latency, timestamp, and model count without leaking
credentials.

The tab also shows a card for every provider that the backend reports, including
providers with zero models or a missing key. Model groups stay collapsed and
searchable below the cards, so a large live catalog such as OpenRouter stays easy
to browse. Open any model in the playground from its row.

### Hardware

This tab shows the detected memory, CPU, and accelerators. An override changes
only how the finder ranks local models, not routing.

## Responsive behavior

At desktop widths, the left evidence index remains visible. On smaller screens it
becomes a five-item bottom navigation bar, and wide tables and canvases keep
their specialized scroll, list, or inspector behavior. Critical layouts are
verified at 1440×900, 1280×720, 1024×768, and 390×844.

## Production-state policy

Every route must make the loading, empty, partial, stale or error, disabled or
read-only, and no-match states distinguishable with text and a safe action.
Controls that have no server capability are omitted, so production contains no
mock metrics or inert actions. The capability and exclusion record is maintained
in
[the migration matrix](evidence-ledger-migration.md).
