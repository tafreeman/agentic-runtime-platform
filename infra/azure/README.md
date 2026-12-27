# Azure reference template

The Bicep files in this directory describe a possible managed deployment. They
are not deployed by the repository's normal CI and do not prove that a live
Azure environment exists.

## Service mapping

| Local component | Azure resource |
| --- | --- |
| FastAPI replicas and nginx entry point | Azure Container Apps |
| Shared Redis circuit-breaker state | Azure Cache for Redis |
| Container image | Azure Container Registry |
| Logs and traces | Log Analytics and Application Insights |
| Registry access | User-assigned managed identity with `AcrPull` |

The template's minimum replica count defaults to two.

## Parameters and secrets

`main.bicepparam.example` is a placeholder file, so copy it to `main.bicepparam`
before an authorized deployment. Git does not ignore that copy, so take care not
to commit it.

`agenticApiKey` is a required `@secure()` parameter (no default) wired to the
container's `AGENTIC_API_KEY`, so the externally exposed API cannot be deployed
unauthenticated. Export `AGENTIC_API_KEY` in the deploying environment; the
example param file reads it with `readEnvironmentVariable`.

The template resolves service-generated values at deployment time and uses a
managed identity for registry pulls. Do not add Redis keys, connection strings,
provider tokens, or service-principal secrets to committed parameter files.

## Validate without deploying

You can compile and lint the template without touching a subscription. From the
repository root:

```powershell
az bicep install
az bicep build --file infra\azure\main.bicep
az bicep lint --file infra\azure\main.bicep
```

`build` creates `main.json`, which you should treat as generated output unless a
workflow explicitly requires it.

## Deployment workflow

`.github/workflows/infra-deploy.yml` is manually triggered. It requires a
typed confirmation and runs an Azure `what-if` preview before deployment, and its
authentication design uses GitHub OIDC rather than a stored client secret.

As committed, its preview and deploy steps cannot succeed, because they read
`infra/azure/main.bicepparam`, which is not in the repository, and the job does
not set the `AGENTIC_API_KEY` variable that the parameter file needs.

A manual workflow is still a real, billable infrastructure action. Review the
subscription, region, resource names, SKU costs, identity permissions, and
`what-if` output before authorizing it.

The current local load evidence is documented separately in
[the load harness](../../load/README.md).
