# UI end-to-end tests

These Playwright tests exercise the React dashboard against a real local
FastAPI process, so a failure can come from either side.

## Run

Install the dependencies and the browser, then run the suite from
`agentic-workflows-v2/ui/`:

```powershell
npm install
npx playwright install chromium
npm run test:e2e
```

Run one spec, repeat the whole suite, or open the Playwright UI:

```powershell
npm run test:e2e -- streaming.spec.ts
npm run test:e2e:5x
npm run test:e2e:ui
```

`test:e2e:5x` runs the whole suite five times in a row and stops at the first failure.
Pull requests run the suite once (`npm run test:e2e` in the `e2e-streaming` CI job),
while the nightly workflow (`nightly.yml`) runs `test:e2e:5x` for the full suite plus a
50x loop of `streaming.spec.ts` that feeds the flake-rate and service-level objective
(SLO) gates.

## Test environment

`playwright.config.ts` starts and owns:

- FastAPI on `127.0.0.1:8010`;
- Vite on `127.0.0.1:5173`.

It sets `AGENTIC_NO_LLM=1` for the backend, so this default E2E path does not require
provider credentials. It does not reuse existing services either, so stop anything
already using those ports before you run the suite.

The Python command uses `agentic-workflows-v2/.venv` when present and otherwise
uses `python` from `PATH`, so install the runtime and its test dependencies there
before starting Playwright.

## Coverage

The current specs cover:

- application shell and navigation;
- workflow parameters and run submission;
- run list and run detail views;
- live streaming, reconnect behavior, and first-span timing;
- datasets and evaluation pages;
- model probe and settings pages;
- chat playground behavior.

The exact list is the `*.spec.ts` files in this directory.

## Conventions

- Prefer roles, labels, and `data-testid` selectors over CSS class names.
- Keep provider calls disabled unless a test is explicitly marked and isolated
  as a live integration test.
- Use route mocks only for the boundary a test owns, and do not mock the UI logic
  under test.
- Keep retries at zero, because repeated CI runs measure flakes instead of hiding
  them.
- Preserve Playwright traces, screenshots, and videos from failures.

The test timeout is 90 seconds and the assertion timeout is 10 seconds by default.
Override them only when the behavior itself has a longer documented bound.

## CI

The root `.github/workflows/ci.yml` runs the suite once per pull request and
uploads failure artifacts, and `.github/workflows/nightly.yml` does the repeated runs.
