# Security hardening

This guide covers the security controls built into the FastAPI server and its
tools, so you know what to turn on before anyone else can reach the server. It
does not replace a deployment threat model, network policy, secret manager or
incident-response plan.

See [Configuration](../configuration.md) for every setting and
[Known limitations](../KNOWN_LIMITATIONS.md) for remaining gaps.

## Before exposing the server

Do at least these things first:

1. Enable API-key or OIDC authentication.
2. Put TLS and an ingress or API gateway in front of the server.
3. Restrict CORS to the deployed frontend origins.
4. Set a dedicated file-tool root.
5. Keep shell commands disabled unless a reviewed workflow needs them.
6. Register an approval provider before enabling tools with side effects.
7. Keep private-address blocking enabled for HTTP tools.
8. Add gateway-level rate limits for multi-replica deployments.
9. Choose durable, access-controlled storage for runs, replay events and
   audit records.
10. Decide which prompt, output, trace and audit fields you may keep.

These steps matter because the defaults are set for local development, with
open API routes and localhost CORS origins, not for a server on the internet.

## Authentication

### API key

Set `AGENTIC_API_KEY` to require a key on every `/api/*` route except the
public paths listed below:

```dotenv
AGENTIC_API_KEY=<secret-from-your-secret-manager>
```

Clients can send either header:

```http
Authorization: Bearer <key>
```

```http
X-API-Key: <key>
```

The server compares keys in constant time, so response timing does not reveal
how much of a guessed key was right. When no key is configured and OIDC is
disabled, API routes are open to anyone who can reach the server.

These paths stay public:

- `/api/health` and paths below it, including `/api/health/ready`
- `/docs`
- `/openapi.json`
- `/redoc`
- `/metrics`, when enabled
- non-API static UI paths

The WebSocket endpoint checks the browser origin and accepts the same API key,
or an OIDC bearer token when OIDC is on. Send the credential in a header,
because the server closes a WebSocket that passes a token in the query string.

The server reads the key on every request, but how you change a running
process's environment depends on your platform, so test your secret provider
or restart process before you rely on live key rotation.

### OIDC

OIDC mode checks the JWT signature, issuer, audience, expiry and subject, and
accepts only the algorithms in the allowlist, which defaults to `RS256`. It
allows 60 seconds of clock skew and caches the JWKS, the identity provider's
published set of signing keys, for 300 seconds.

```dotenv
AGENTIC_OIDC_ENABLED=1
AGENTIC_OIDC_ISSUER=https://identity.example.com/
AGENTIC_OIDC_AUDIENCE=agentic-runtime
AGENTIC_OIDC_JWKS_URL=https://identity.example.com/.well-known/jwks.json
AGENTIC_OIDC_ALGORITHMS=RS256
```

Startup fails if OIDC is enabled without an issuer, audience or JWKS URL, so a
missing setting shows up at deploy time rather than as rejected logins.
`AGENTIC_API_KEY` still works as a compatibility fallback in OIDC mode, so a
client holding the key is accepted alongside token holders.

Keep the algorithm list narrow, because each extra algorithm is another way a
forged token might be accepted. Test key rotation, a JWKS outage, expired
tokens, wrong audiences and clock skew before you depend on OIDC.

## Tenant scope

OIDC-authenticated requests can derive tenant scope from validated tenant or
organization claims. Without OIDC, the compatibility header `X-Tenant-ID`
selects the run and dataset directory.

`X-Tenant-ID` is supplied by the client and is not an authorization boundary.
Do not use header-based tenant scope to isolate untrusted customers from each
other, because any client can set the header to another tenant's ID.

For multi-tenant deployments, do these things yourself:

- Derive tenant identity from validated credentials.
- Enforce authorization before anyone reads or writes tenant data.
- Isolate storage and encryption keys as your policy requires.
- Test cross-tenant filenames and dataset IDs.
- Review audit records per tenant.

## Rate limits and failed-login lockout

The application applies a global limit of `60/minute` per client IP by default,
and this setting changes it:

```dotenv
AGENTIC_RATE_LIMIT_DEFAULT=60/minute
```

The counter is in-process, so several replicas do not share one limit, and the
address the application sees may be a proxy's unless forwarding is configured
correctly. Enforce the authoritative limit at the ingress or API gateway for
those reasons.

Two flags let the server run without the application limit, and both exist for
tests and short-term exceptions:

```dotenv
AGENTIC_RATE_LIMIT_DISABLED=1
AGENTIC_DISABLE_RATE_LIMITING=1
```

Do not set them in a normal production deployment. The first turns off the
middleware, and the second lets the server start without the optional
`slowapi` package, which it otherwise refuses to do.

Failed authentication is also tracked per client IP address, for API keys and
OIDC tokens alike, and repeated failures lock that address out:

| Setting | Default |
| --- | ---: |
| `AGENTIC_AUTH_LOCKOUT_WINDOW_SECONDS` | `60` |
| `AGENTIC_AUTH_LOCKOUT_THRESHOLD` | `5` |
| `AGENTIC_AUTH_LOCKOUT_DURATION_SECONDS` | `300` |

The request that reaches the threshold and every request during the lockout
get HTTP 429 with `Retry-After`, and a successful authentication clears that
IP's failure history. Like the rate limit, this state is kept per process, so
each replica counts failures on its own.

## Request and model-loop sanitization

JSON request bodies pass through sanitization middleware, which sorts each
body into one of four classes:

| Class | Result |
| --- | --- |
| clean | Passes through unchanged |
| requiring approval | Passes through unchanged, so this class adds no gate by itself |
| redacted | The body is replaced with the sanitized text |
| blocked | HTTP 422 |

The middleware fails closed, so a sanitizer problem rejects requests instead of
letting them through unchecked. The server refuses to start when the sanitizer
cannot initialize, and at request time an uninitialized sanitizer returns 503
and an unexpected sanitizer error returns 500. `AGENTIC_SANITIZER_FAIL_OPEN=1`
removes the fail-closed behavior, so a sanitizer that cannot start or raises an
error lets requests through unchecked. Use it only for isolated diagnosis.

Sanitization of the agent's model loop is a separate control, and it is enabled
by default:

```dotenv
AGENTIC_SANITIZE_AGENT_LOOP=1
```

This setting checks content returned by tools or retrieval before it goes back to
the model, which is where an instruction hidden in a fetched page or file would
reach it. What happens to content that fails depends on the engine:

- The native engine blocks any content that fails the check.
- The default LangChain engine withholds a failing result only from `web_search`
  and `http_get`, and it also masks secrets in each step's final response. File
  and shell output passes unchanged with a logged warning, because ordinary
  source code often matches the injection patterns, so an instruction planted in
  a repository you review can still reach the model on the default engine.

An unrecognized value counts as on, so a typo in the setting cannot turn it off,
and the check is skipped in no-LLM mode, where no model receives the content.
Sanitization reduces risk, but it cannot prove that an instruction is safe or
true.

## File, Git, and shell tools

File and Git tools refuse operations until a sandbox root is configured, and
they keep every path inside that root once it is set:

```dotenv
AGENTIC_FILE_BASE_DIR=C:\agentic-data
```

Use a dedicated directory that holds no application source, credentials or
system files, and apply operating-system permissions as well as the
application's path check.

Shell commands are disabled while the allowlist is empty, which is the default:

```dotenv
AGENTIC_SHELL_ALLOWED_COMMANDS=
```

If a workflow requires shell access, list executable basenames:

```dotenv
AGENTIC_SHELL_ALLOWED_COMMANDS=python,git
```

An allowlist entry permits the executable, not a safe subset of its arguments.
Interpreters and Git can still read, write, run code or contact remote systems,
so run the server with a restricted OS account and container or host controls.

The `execute_python` tool is separate from the shell allowlist, so an empty
allowlist does not disable it. It runs code in a child process with the
server's own file and network access, and its denylist can be bypassed, so it
is not a security boundary and its only real control is the approval gate.

## HTTP tool and SSRF controls

Private, loopback, link-local, reserved, shared-address-space (RFC 6598,
`100.64.0.0/10`) and known cloud-metadata addresses are blocked by default:

```dotenv
AGENTIC_BLOCK_PRIVATE_IPS=1
```

The HTTP tools validate DNS results and redirect targets, so a public hostname
that resolves or redirects to a blocked address is still refused. Metadata
addresses remain blocked even when private-address blocking is disabled.

Application checks cannot replace egress controls, so restrict outbound network
destinations at the firewall, container network, service mesh or cloud policy.
Set `AGENTIC_BLOCK_PRIVATE_IPS=0` only when a reviewed workflow must contact
internal services and compensating controls are in place.

## Approval gates

A tool call needs approval when the tool declares `requires_approval=True`, when
`AGENTIC_REQUIRE_TOOL_APPROVAL=1` is set, or when the tool name appears in
`AGENTIC_APPROVAL_REQUIRED_TOOLS`. Both engines apply these rules to every tool,
including read-only ones such as `file_read` when you turn on the global flag or
list them by name.

High-impact built-ins, such as command execution, file changes and
state-changing HTTP calls, need approval by default. So does every MCP tool, and
so does the first use of each MCP server, because a server in `.mcp.json` can be
any command. The approval request shows that command and its arguments, so keep
secrets in the entry's `env` or `headers`, which it shows by name only.

If a gated tool has no registered provider, the call is denied, so turning on
a gate without a provider blocks that tool instead of letting it run. The
default approval timeout is 1,800 seconds, and a value of `0` or less waits
with no limit:

```dotenv
AGENTIC_APPROVAL_TIMEOUT_SECONDS=1800
```

To let a person decide in the dashboard, turn on the approval queue. The live run
page then shows each waiting call with its arguments and deadline, and the run
waits for the answer:

```dotenv
AGENTIC_APPROVAL_QUEUE=1
```

Turn on `AGENTIC_API_KEY` or OIDC with it. The server has no separate approver
role, so anyone who can open a run can approve its calls, and with neither
setting that is anyone who can reach the server. Keep one server process,
because the queue lives in its memory. A restart denies every waiting call.
`AGENTIC_APPROVAL_MAX_PENDING` limits how many calls can wait at once.

For unattended runs, register your own `ApprovalProvider` at application startup
instead, and test how it handles a denial, a timeout, a provider failure and a
duplicate request.

Do not use `AutoApproveProvider` as a substitute for reviewing whether a tool
needs a gate.

## CORS and browser access

Set only the deployed browser origins:

```dotenv
AGENTIC_CORS_ORIGINS=https://app.example.com
```

Separate several origins with commas. The defaults allow `localhost` and
`127.0.0.1` on ports 5173, 8000 and 8010 for the development servers, so
replace them with your real frontend origins in production.

CORS controls which browser pages can read responses, so it is not
authentication and it does not restrict clients outside a browser, such as a
script or another server.

## Audit, tracing, and metrics

Audit logging is off by default:

```dotenv
AUDIT_LOG_ENABLED=1
AUDIT_LOG_BACKEND=file
AUDIT_LOG_FILE_PATH=C:\agentic-data\audit.jsonl
```

The supported backends are `file` and `redis`. Without a path, the file
backend writes `.agentic_audit.jsonl` in the working directory. The application
only appends to that file, but anyone with filesystem access can still change
or delete it, so protect, ship, retain and verify audit records outside the
process.

Tracing and metrics are also opt-in:

```dotenv
AGENTIC_TRACING=1
AGENTIC_TRACE_SENSITIVE=0
AGENTIC_METRICS=1
```

`/metrics` is public so that a scraper can reach it without credentials, so
protect it at the network layer if metric names or labels are sensitive. Keep
sensitive trace content disabled with `AGENTIC_TRACE_SENSITIVE=0` unless
collection and retention have been approved.

## Middleware order

Inbound HTTP requests pass through these layers in order, with CORS outermost so
that preflight responses return before any other layer can reject the request:

1. CORS
2. global rate limiting
3. request metrics
4. trace-context handling
5. sanitization
6. OIDC or API-key authentication

Some public paths bypass authentication and application rate limiting as
described above, but network controls still apply to them.

## Verification

Before release, check the deployed instance, not only the source
configuration:

- An unauthenticated request to a protected route returns 401.
- Invalid tokens trigger lockout and `Retry-After`.
- Liveness and readiness probes have the network exposure you intend.
- Unapproved file, shell and HTTP changes are denied.
- File traversal and private-address requests are rejected.
- A tenant cannot read another tenant's runs or datasets.
- Audit events arrive in durable storage.
- Traces leave out content you have not approved for collection.
- Ingress rate limits work across replicas.
- Provider, Redis and approval-service failures produce the response you expect.

Use [Troubleshooting](troubleshooting.md) for diagnostics and
[Deployment](../deployment-guide.md) for the runtime setup.
