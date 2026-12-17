set shell := ["sh", "-cu"]
set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

venv_python := if os() == "windows" { ".venv/Scripts/python.exe" } else { ".venv/bin/python" }
backend_port := "8010"
frontend_port := "5173"

default:
    @just --list

[windows]
_require-venv:
    if (-not (Test-Path "{{venv_python}}")) { throw "Virtual environment not found at {{venv_python}}. Run: just setup" }

[unix]
_require-venv:
    test -x "{{venv_python}}" || { echo "Virtual environment not found at {{venv_python}}. Run: just setup" >&2; exit 1; }

[windows]
venv:
    if (-not (Test-Path "{{venv_python}}")) { python -m venv .venv }

[unix]
venv:
    test -x "{{venv_python}}" || python3 -m venv .venv

[windows]
setup: venv
    & "{{venv_python}}" -m pip install --upgrade pip
    & "{{venv_python}}" -m pip install -e . -c ci-constraints.txt
    & "{{venv_python}}" -m pip install -e "./agentic-workflows-v2[dev,server,langchain,tracing]" -c ci-constraints.txt
    & "{{venv_python}}" -m pip install -e "./agentic-v2-eval[dev]" -c ci-constraints.txt
    npm --prefix agentic-workflows-v2/ui install

[unix]
setup: venv
    "{{venv_python}}" -m pip install --upgrade pip
    "{{venv_python}}" -m pip install -e . -c ci-constraints.txt
    "{{venv_python}}" -m pip install -e "./agentic-workflows-v2[dev,server,langchain,tracing]" -c ci-constraints.txt
    "{{venv_python}}" -m pip install -e "./agentic-v2-eval[dev]" -c ci-constraints.txt
    npm --prefix agentic-workflows-v2/ui install

# Regenerate ci-constraints.txt from uv.lock. Run after changing dependencies
# or uv.lock; the `lockfile-constraints` CI job fails if it is out of date.
update-constraints:
    uv export --locked --no-hashes --no-emit-workspace --all-packages --all-extras -o ci-constraints.txt

# Reconcile a grouped Dependabot pip PR. Dependabot bumps pyproject/ci-constraints.txt
# but NOT uv.lock, so the lock must be re-resolved by hand: this upgrades uv.lock to
# the latest allowed versions and regenerates ci-constraints.txt so the
# lockfile-constraints CI job passes. Review the diff, then commit + push to the PR.
relock:
    uv lock --upgrade
    uv export --locked --no-hashes --no-emit-workspace --all-packages --all-extras -o ci-constraints.txt

[windows]
test: _require-venv
    & "{{venv_python}}" -m pytest agentic-workflows-v2/tests -v
    & "{{venv_python}}" -m pytest agentic-v2-eval/tests -v
    & "{{venv_python}}" -m pytest tests/e2e -v
    npm --prefix agentic-workflows-v2/ui test

[unix]
test: _require-venv
    "{{venv_python}}" -m pytest agentic-workflows-v2/tests -v
    "{{venv_python}}" -m pytest agentic-v2-eval/tests -v
    "{{venv_python}}" -m pytest tests/e2e -v
    npm --prefix agentic-workflows-v2/ui test

[windows]
docs: _require-venv
    & "{{venv_python}}" agentic-workflows-v2/scripts/check_docs_refs.py
    & "{{venv_python}}" scripts/check-doc-drift.py
    & "{{venv_python}}" scripts/generate_doc_stats.py --check

[unix]
docs: _require-venv
    "{{venv_python}}" agentic-workflows-v2/scripts/check_docs_refs.py
    "{{venv_python}}" scripts/check-doc-drift.py
    "{{venv_python}}" scripts/generate_doc_stats.py --check

# Build the exact release artifacts, validate metadata, then install all wheels
# into an isolated environment and exercise public imports and CLI entry points.
[windows]
release-check: _require-venv
    uv pip install --python "{{venv_python}}" build twine
    & "{{venv_python}}" -m build --sdist --wheel .
    & "{{venv_python}}" -m build --sdist --wheel agentic-workflows-v2
    & "{{venv_python}}" -m build --sdist --wheel agentic-v2-eval
    & "{{venv_python}}" -m twine check dist/* agentic-workflows-v2/dist/* agentic-v2-eval/dist/*
    & "{{venv_python}}" scripts/verify_release_artifacts.py

[unix]
release-check: _require-venv
    uv pip install --python "{{venv_python}}" build twine
    "{{venv_python}}" -m build --sdist --wheel .
    "{{venv_python}}" -m build --sdist --wheel agentic-workflows-v2
    "{{venv_python}}" -m build --sdist --wheel agentic-v2-eval
    "{{venv_python}}" -m twine check dist/* agentic-workflows-v2/dist/* agentic-v2-eval/dist/*
    "{{venv_python}}" scripts/verify_release_artifacts.py

# UI gate in one command: unit tests (incl. design-drift + contrast guards),
# coverage floors, then the production build. Optionally runs the Impeccable
# detector when IMPECCABLE_DETECT points at its detect.mjs.
[windows]
ui-check:
    npm --prefix agentic-workflows-v2/ui run test:coverage
    npm --prefix agentic-workflows-v2/ui run build
    if ($env:IMPECCABLE_DETECT) { node "$env:IMPECCABLE_DETECT" --json agentic-workflows-v2/ui/src } else { Write-Host "IMPECCABLE_DETECT not set; skipping the Impeccable detector" }

[unix]
ui-check:
    npm --prefix agentic-workflows-v2/ui run test:coverage
    npm --prefix agentic-workflows-v2/ui run build
    if [ -n "${IMPECCABLE_DETECT:-}" ]; then node "$IMPECCABLE_DETECT" --json agentic-workflows-v2/ui/src; else echo "IMPECCABLE_DETECT not set; skipping the Impeccable detector"; fi

[windows]
dev:
    & "./agentic-workflows-v2/scripts/start-dev.ps1" -BackendPort {{backend_port}} -FrontendPort {{frontend_port}} -ApiProxyTarget "http://127.0.0.1:{{backend_port}}"

[windows]
dev-reload:
    & "./agentic-workflows-v2/scripts/start-dev.ps1" -Reload -BackendPort {{backend_port}} -FrontendPort {{frontend_port}} -ApiProxyTarget "http://127.0.0.1:{{backend_port}}"

[windows]
dev-stop:
    & "./agentic-workflows-v2/scripts/stop-dev.ps1"

[windows]
dev-status:
    & "./agentic-workflows-v2/scripts/status-dev.ps1"

compose-up:
    docker compose up --build backend frontend otel-collector jaeger

compose-down:
    docker compose down --remove-orphans

compose-logs service="backend":
    docker compose logs -f {{service}}
