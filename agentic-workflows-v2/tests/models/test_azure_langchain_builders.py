"""Azure models on the LangGraph (``--adapter langchain``) engine.

The native engine has served ``azure:`` and ``azure-foundry:`` for a while,
but the LangGraph factory had no builder for either: ``azure:`` raised
"Unsupported model provider", and ``azure-foundry:`` was missing from the
known prefixes, so it fell through to Ollama as a bare model name and was
sent to ``localhost:11434``. LangGraph is the CLI default, so these tests lock
both prefixes to real builders that read the same env vars as the native
backends.
"""

from __future__ import annotations

import pytest

from agentic_v2.langchain.model_builders import (
    build_azure_foundry_model,
    build_azure_model,
)
from agentic_v2.langchain.model_utils import PROVIDER_ENV_KEYS, is_provider_available
from agentic_v2.langchain.models import (
    _KNOWN_PREFIXES,
    _PREFIX_BUILDERS,
    get_chat_model,
)

pytest.importorskip("langchain_openai")

_AZURE_VARS = (
    "AZURE_OPENAI_API_KEY",
    "AZURE_OPENAI_ENDPOINT",
    "AZURE_OPENAI_API_VERSION",
    "AZURE_FOUNDRY_API_KEY",
    "AZURE_FOUNDRY_ENDPOINT",
    "AZURE_FOUNDRY_API_VERSION",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _AZURE_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)


class TestRegistration:
    def test_both_prefixes_have_builders(self) -> None:
        builders = dict(_PREFIX_BUILDERS)
        assert builders["azure:"] is build_azure_model
        assert builders["azure-foundry:"] is build_azure_foundry_model

    def test_foundry_is_matched_before_azure(self) -> None:
        order = [prefix for prefix, _ in _PREFIX_BUILDERS]
        assert order.index("azure-foundry:") < order.index("azure:")

    def test_foundry_is_a_known_prefix(self) -> None:
        assert "azure-foundry:" in _KNOWN_PREFIXES

    def test_providers_are_gated_on_their_keys(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert PROVIDER_ENV_KEYS["azure"] == ["AZURE_OPENAI_API_KEY"]
        assert PROVIDER_ENV_KEYS["azure-foundry"] == ["AZURE_FOUNDRY_API_KEY"]
        assert is_provider_available("azure") is False
        assert is_provider_available("azure-foundry") is False
        monkeypatch.setenv("AZURE_OPENAI_API_KEY", "k")
        monkeypatch.setenv("AZURE_FOUNDRY_API_KEY", "f")
        assert is_provider_available("azure") is True
        assert is_provider_available("azure-foundry") is True


class TestAzureOpenAI:
    def test_builds_deployment_client(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AZURE_OPENAI_API_KEY", "azure-key")
        monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://res.openai.azure.com/")

        model = get_chat_model("azure:my-gpt4o", temperature=0.2)

        assert type(model).__name__ == "AzureChatOpenAI"
        assert model.deployment_name == "my-gpt4o"
        assert model.azure_endpoint == "https://res.openai.azure.com"
        assert model.openai_api_version == "2024-10-21"
        assert model.temperature == 0.2

    def test_api_version_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AZURE_OPENAI_API_KEY", "azure-key")
        monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://res.openai.azure.com")
        monkeypatch.setenv("AZURE_OPENAI_API_VERSION", "2025-01-01-preview")
        model = get_chat_model("azure:dep")
        assert model.openai_api_version == "2025-01-01-preview"

    @pytest.mark.parametrize(
        "missing", ["AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT"]
    )
    def test_missing_setting_names_the_variable(
        self, monkeypatch: pytest.MonkeyPatch, missing: str
    ) -> None:
        monkeypatch.setenv("AZURE_OPENAI_API_KEY", "azure-key")
        monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://res.openai.azure.com")
        monkeypatch.delenv(missing)
        with pytest.raises(ValueError, match=missing):
            get_chat_model("azure:dep")


class TestAzureFoundry:
    def test_builds_openai_compatible_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AZURE_FOUNDRY_API_KEY", "foundry-key")
        monkeypatch.setenv(
            "AZURE_FOUNDRY_ENDPOINT", "https://res.services.ai.azure.com/models/"
        )

        model = get_chat_model("azure-foundry:Phi-4")

        assert type(model).__name__ == "ChatOpenAI"
        assert model.model_name == "Phi-4"
        assert model.openai_api_base == "https://res.services.ai.azure.com/models"
        assert model.default_headers == {"api-key": "foundry-key"}
        assert model.default_query == {"api-version": "2024-05-01-preview"}

    def test_never_falls_through_to_ollama(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(ValueError, match="AZURE_FOUNDRY_API_KEY"):
            get_chat_model("azure-foundry:Phi-4")
