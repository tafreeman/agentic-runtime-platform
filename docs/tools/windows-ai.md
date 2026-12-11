# Windows AI and Phi Silica

`tools.llm.windows_ai.WindowsAIModel` runs Phi Silica, the small language model
behind the Windows AI APIs, through the repository's .NET bridge:

```text
tools/llm/windows_ai_bridge/PhiSilicaBridge.csproj
```

Python does not call the Windows AI API directly. It starts the bridge with
`dotnet run` for every availability check and every generation request, so each
call starts a new .NET process and pays that start-up time again.

## Prerequisites

The integration needs every one of these prerequisites before the bridge can
load Phi Silica:

- Windows
- a device and Windows configuration that expose Phi Silica
- a compatible .NET SDK on `PATH`
- the bridge project and its Windows App SDK dependencies
- Limited Access Feature settings, when the installed Windows or App SDK channel
  requires them

The processor name alone does not tell you whether a machine is supported, so
run the bridge check below before you plan any work around Phi Silica.

## Check availability

From the repository root:

```powershell
python -m tools.llm.windows_ai --info
```

Or from Python:

```python
from tools.llm.windows_ai import (
    check_windows_ai_available,
    get_model_info,
)

print(check_windows_ai_available())
print(get_model_info())
```

The availability check runs this command and parses the bridge's JSON output:

```text
dotnet run --project <bridge-project> -- --info
```

A result of `available: true` tells you more than a successful build does, but
only a real generation request proves that the model answers on this device,
so follow the check with one short request.

## Generate text

```python
from tools.llm.windows_ai import WindowsAIModel

model = WindowsAIModel(verbose=True)
response = model.generate(
    "Explain this stack trace.",
    system_instruction="Answer for a software engineer.",
    temperature=0.2,
    max_tokens=600,
)
print(response)
```

Four behaviors of the wrapper affect how you call it and how you handle the
returned text:

- The constructor runs the availability check and raises when Phi Silica is not
  available.
- Each generation request has a 120-second subprocess timeout.
- `temperature` and `max_tokens` are only logged in verbose mode. The bridge
  never receives them.
- `generate()` catches every failure and returns a string that starts with
  `[ERROR]` instead of raising.

Check for the `[ERROR]` prefix before you treat a response as model output,
because a failed call returns normally and would otherwise read as an answer.

## Shared client

The root shared client routes the `windows-ai:` prefix to this wrapper, so a
script that already uses `LLMClient` can reach Phi Silica by model name:

```python
from tools.llm.llm_client import LLMClient

response = LLMClient.generate_text(
    "windows-ai:phi-silica",
    "Summarize this change.",
)
```

The text after the prefix is ignored, because the bridge exposes one model.
The adapter imports a top-level module named `windows_ai`, so it finds the
wrapper only when `tools/llm` is on `sys.path`. Otherwise the call fails with an
`LLMClientError` that says the Windows AI integration is not available. When the
wrapper does load, a failed generation still comes back as an `[ERROR]` string
rather than an exception, so test the failure paths your caller depends on.

## Limited Access Feature settings

When the Windows API requires Limited Access Feature credentials, the bridge
reads:

```dotenv
PHI_SILICA_LAF_FEATURE_ID=<feature-id>
PHI_SILICA_LAF_TOKEN=<token>
PHI_SILICA_LAF_ATTESTATION=<attestation>
```

Treat these values as credentials, which means you do not commit them to the
repository or print them in diagnostic output.

## Diagnose a failure

Run these diagnostic checks in order, because each one depends on the previous
check passing:

1. `dotnet --info`
2. `dotnet build .\tools\llm\windows_ai_bridge\PhiSilicaBridge.csproj`
3. `dotnet run --project .\tools\llm\windows_ai_bridge\PhiSilicaBridge.csproj -- --info`
4. `python -m tools.llm.windows_ai --info`
5. one short generation request

Common results:

| Result | Meaning |
| --- | --- |
| `Not running on Windows` | The bridge is unavailable on this platform |
| `Bridge project not found` | The repository path or installation is incomplete |
| `dotnet not found` | Install or expose a compatible .NET SDK |
| `available: false` with a bridge error | Read the returned Windows/Phi Silica error |
| `Bridge --info timed out` | The .NET or Windows AI initialization did not finish in the check timeout |
| `[ERROR] Phi Silica request timed out (120s)` | Generation exceeded the Python subprocess timeout |

Keep the full `--info` result, the Windows build, the bridge revision and the
device model with any benchmark evidence, because whether Phi Silica runs on a
machine depends on all four.
