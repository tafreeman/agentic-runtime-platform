# Operations

Use these pages when you move the FastAPI server from a laptop to a shared
deployment, so you configure, secure and check it the same way each time.

## Before deployment

1. Read the [deployment guide](../deployment-guide.md).
2. Set production values from the
   [configuration reference](../configuration.md).
3. Apply the controls in
   [security hardening](security-hardening.md).
4. Review [known limitations](../KNOWN_LIMITATIONS.md).
5. Test the same artifact and environment settings that will run in
   production.

The development command is not a production process manager, so run the server
behind a proxy or platform service that restarts it, keep secrets outside the
image and point your health checks at these two routes:

```text
GET /api/health
GET /api/health/ready
```

`/api/health` is a liveness check that runs no dependency checks and also
reports whether the server is in no-LLM mode. `/api/health/ready` is the
readiness check, which checks Redis when `redis_url` is set and returns `503`
when Redis does not answer. It also reports open circuit breakers and degraded
model selections, but those do not make it fail, and it does not check model
providers, so a ready server can still fail every model call.

## During operation

- Use structured logs and preserve the `run_id` for each workflow.
- Monitor failed steps, retries, model routing, provider errors and latency.
- Keep workflow run storage on durable storage if run history matters.
- Confirm that each replica can reach the same required configuration and
  state.
- Treat model and evaluator output as untrusted data at system boundaries.

When one of these checks fails, see [troubleshooting](troubleshooting.md), which
covers startup, API, model, workflow and UI problems.

## Related references

| Page | Use it for |
| --- | --- |
| [Runtime API contracts](../api-contracts-runtime.md) | Routes and request shapes |
| [Architecture](../ARCHITECTURE.md) | Component and execution boundaries |
| [No-LLM mode](../NO_LLM_MODE.md) | Deterministic and provider-free checks |
| [Migration guide](../MIGRATIONS.md) | Breaking changes between versions |
