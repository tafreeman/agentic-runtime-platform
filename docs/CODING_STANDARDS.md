# Coding standards

This page summarizes how to write code that fits the repository, so your change
reads like the code around it. The configuration files and CI workflows are what
enforce these rules.

## Python

- Use Python 3.11 or newer, and indent with four spaces.
- Use Black for formatting with an 88-character target, and Ruff for linting and
  import ordering.
- Use `snake_case` for modules, functions, and variables, `PascalCase` for
  classes, and `UPPER_CASE` for constants.
- Type public interfaces and any code covered by a strict mypy target.
- Use Pydantic v2 APIs:

  | Do not use | Use |
  |---|---|
  | `model.dict()` | `model.model_dump()` |
  | `Model.parse_obj(data)` | `Model.model_validate(data)` |
  | `Model.__fields__` | `Model.model_fields` |
  | `model.copy()` | `model.model_copy()` |

The workspace root and package `pyproject.toml` files define the active Ruff,
Black, pytest, coverage, and mypy settings, so do not copy rule lists into a new
configuration file.

## Type boundaries

CI checks every module of the runtime package with mypy's
`--disallow-untyped-defs` and `--warn-return-any`, and the evaluation package with
`strict = true`. The runtime check also uses `--follow-imports=skip`, so CI can
flag a return value that a local mypy run accepts.

Do not weaken a type check globally to fix one error, because that hides every
later error of the same kind. Instead, prefer:

1. a more precise annotation;
2. a narrow runtime validation;
3. a local, explained ignore when an external library is incorrectly typed.

Public wire models require special care, so you must treat a breaking change to a
saved result, HTTP request, HTTP response, or event as an API change.

## Design

- Keep changes inside the owning package.
- Prefer small functions and modules with one clear responsibility.
- Do not mutate a caller's input unless the API explicitly documents mutation.
- Reuse the existing model router, execution context, error classification,
  secret provider, and tool boundaries.
- Keep workflow YAML declarative; do not hide workflow behavior in import side
  effects.
- Split files before they become difficult to review.
  [ADR-055](adr/ADR-055-file-size-exception-register.md) records the approved
  exceptions.

Material changes to engines, public contracts, storage, authentication, or
security boundaries require an ADR, and the [ADR index](adr/ADR-INDEX.md) helps
you find related decisions and the next number.

## Errors and logs

- Catch only the exception you can handle, preserve useful context when you wrap
  it, and do not use an empty `except` block.
- Use the repository logger in library and server code. CLI commands may write
  intentional user output, so do not replace those messages with application logs.
- Never log credentials, authorization headers, private prompts, or direct
  personal data.
- Do not assume middleware redaction will repair unsafe logging.

## Tests

- Add a regression test with a behavior change, using pytest for Python, Vitest
  for UI units, and Playwright for browser flows.
- Keep normal unit tests deterministic and key-free, so they run without a
  provider.
- Use a registered `slow`, `e2e`, or `integration` marker when appropriate.
- Report live-provider coverage separately from mocked or placeholder coverage.
- Treat flaky tests as defects.

Configured floors:

| Area | Floor |
|---|---|
| Runtime Python coverage | 84% |
| Evaluation Python coverage | 80% |
| UI lines, statements, and functions | 60% |
| UI branches | 56% current ratchet |

The config files remain authoritative if these values change.

## React and TypeScript

- Name React components `PascalCase.tsx`, and give hooks a `use` prefix.
- Keep API calls and wire types under `ui/src/api/`.
- Reuse design tokens instead of embedding unrelated color values.
- Test route-level behavior at the page boundary and isolated behavior at the
  component boundary.
- Run the production build, because Vite development resolution can hide an
  import that TypeScript or Rollup rejects.

## Generated contracts

Do not edit generated JSON Schema or TypeScript wire types by hand. Regenerate
them as described in
[Contributing](CONTRIBUTING.md#change-generated-contracts), and commit the
source model and generated artifacts together.

## Secrets and configuration

- Never commit `.env`, provider keys, tokens, or generated private run data.
- Add safe placeholders to `.env.example`, and add behavior and lifecycle details
  to `docs/configuration.md`.
- Resolve runtime secrets through `get_secret()` or `get_first_secret()` rather
  than adding a new direct environment lookup.
- Keep file, shell, HTTP, and tool access fail-closed.

## Validation

Run focused checks while editing and the broad checks in
[Contributing](CONTRIBUTING.md#run-checks) before review. The `just` recipes for
setup and tests work on Linux, macOS, and Windows, but the `just dev*` recipes
need PowerShell on Windows, so other systems should run the underlying commands
from the [development guide](development-guide.md). Use Conventional Commit
subjects such as `fix(server): validate run input`, and see Contributing for the
PR checklist and ADR criteria.
