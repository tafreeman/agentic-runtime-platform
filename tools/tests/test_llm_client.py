"""Unit tests for tools.llm.llm_client — no real LLM calls made."""

from __future__ import annotations

import json
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tools.llm.llm_client import LLMClient, LLMClientError


class TestLLMClientError:
    def test_message_includes_model(self):
        err = LLMClientError("gpt-4o", "something failed")
        assert "gpt-4o" in str(err)
        assert "something failed" in str(err)

    def test_original_error_stored(self):
        original = ValueError("root cause")
        err = LLMClientError("gpt-4o", "wrapper", original_error=original)
        assert err.original_error is original

    def test_no_original_error(self):
        err = LLMClientError("claude-3", "msg")
        assert err.original_error is None

    def test_is_runtime_error(self):
        err = LLMClientError("model", "msg")
        assert isinstance(err, RuntimeError)


class TestPickPreferredModel:
    def test_returns_first_match(self):
        result = LLMClient._pick_preferred_model(
            available=["gpt-4o", "gpt-4o-mini", "claude-3"],
            preferred=["gpt-4o-mini", "gpt-4o"],
        )
        assert result == "gpt-4o-mini"

    def test_returns_none_when_no_match(self):
        result = LLMClient._pick_preferred_model(
            available=["gpt-4o"],
            preferred=["claude-3", "gemini-pro"],
        )
        assert result is None

    def test_empty_available(self):
        result = LLMClient._pick_preferred_model(available=[], preferred=["gpt-4o"])
        assert result is None

    def test_empty_preferred(self):
        result = LLMClient._pick_preferred_model(available=["gpt-4o"], preferred=[])
        assert result is None

    def test_exact_match_required(self):
        result = LLMClient._pick_preferred_model(
            available=["gpt-4o-mini"],
            preferred=["gpt-4o"],  # no trailing -mini
        )
        assert result is None


class TestRemoteProviderGating:
    """Remote providers must be blocked unless PROMPTEVAL_ALLOW_REMOTE=1."""

    @pytest.mark.parametrize(
        "model_name",
        [
            "gpt-4o",
            "gpt-4o-mini",
            "claude-3-haiku",
            "gemini-1.5-pro",
            "openai:gpt-4o",
            "gemini:gemini-1.5-pro",
            "claude:claude-3-haiku",
            "azure-foundry:phi4mini",
            "azure-openai:gpt-4o",
        ],
    )
    def test_remote_blocked_by_default(
        self, model_name: str, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("PROMPTEVAL_ALLOW_REMOTE", raising=False)
        with pytest.raises(RuntimeError, match="Remote provider disabled"):
            LLMClient.generate_text(model_name, "hello")


# (model name given to the client, adapter it must reach, model id the adapter gets)
ROUTES = [
    ("gh:gpt-4o-mini", "call_github_models", "gh:gpt-4o-mini"),
    ("openai:gpt-4o", "call_openai", "gpt-4o"),
    ("gemini:gemini-1.5-pro", "call_gemini", "gemini-1.5-pro"),
    ("claude:claude-3-haiku", "call_claude", "claude-3-haiku"),
    ("gpt-4o-mini", "call_openai", "gpt-4o-mini"),
    ("gemini-1.5-pro", "call_gemini", "gemini-1.5-pro"),
    ("claude-3-haiku", "call_claude", "claude-3-haiku"),
    ("azure-foundry:phi4mini", "call_azure_foundry", "azure-foundry:phi4mini"),
    ("azure-openai:gpt-4o", "call_azure_openai", "azure-openai:gpt-4o"),
]


@pytest.fixture
def remote_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMPTEVAL_ALLOW_REMOTE", "1")
    monkeypatch.setenv("PROMPTS_CACHE_ENABLED", "0")


def _fake_adapter(name: str):
    """Stand in for one provider SDK and answer with the request it received."""

    def adapter(model, prompt, system_instruction, **_options):
        return f"{name}|{model}|{prompt}|{system_instruction}"

    return adapter


@pytest.mark.usefixtures("remote_enabled")
class TestGenerateTextRouting:
    """The reply comes from the right provider, asked for the right thing."""

    @pytest.mark.parametrize(("model_name", "adapter", "model_id"), ROUTES)
    def test_returns_the_providers_reply(
        self,
        model_name: str,
        adapter: str,
        model_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setattr(
            f"tools.llm.provider_adapters.{adapter}", _fake_adapter(adapter)
        )

        result = LLMClient.generate_text(model_name, "question", "be brief")

        assert result == f"{adapter}|{model_id}|question|be brief"

    def test_unknown_model_raises_llm_client_error(self):
        with pytest.raises(LLMClientError, match="Unknown model"):
            LLMClient.generate_text("totally-unknown-model-xyz", "prompt")

    @pytest.mark.parametrize(("model_name", "adapter", "model_id"), ROUTES)
    def test_provider_failure_is_reported_with_its_cause(
        self,
        model_name: str,
        adapter: str,
        model_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ):
        failure = ConnectionError("network down")

        def fail(*_args, **_options):
            raise failure

        monkeypatch.setattr(f"tools.llm.provider_adapters.{adapter}", fail)

        with pytest.raises(LLMClientError, match="network down") as exc_info:
            LLMClient.generate_text(model_name, "prompt")

        assert exc_info.value.original_error is failure
        assert exc_info.value.model == model_name


class _OllamaStub(BaseHTTPRequestHandler):
    status = 200

    def do_POST(self):
        sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        reply = {"response": f"{sent['model']} heard {sent['prompt']}"}
        body = json.dumps(reply if self.status == 200 else {"error": "boom"})
        self.send_response(self.status)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *_args):
        pass


@pytest.fixture
def ollama(monkeypatch: pytest.MonkeyPatch):
    """A local HTTP server in Ollama's place, so the real adapter runs."""
    server = HTTPServer(("127.0.0.1", 0), type("Stub", (_OllamaStub,), {}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OLLAMA_HOST", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("PROMPTS_CACHE_ENABLED", "0")
    monkeypatch.delenv("PROMPTEVAL_ALLOW_REMOTE", raising=False)
    yield server
    server.shutdown()
    server.server_close()


class TestOllamaOverHttp:
    """Ollama is allowed without the remote flag."""

    def test_returns_the_servers_reply(self, ollama: HTTPServer):
        result = LLMClient.generate_text("ollama:llama3", "hi", "be brief")

        assert result == "llama3 heard System: be brief\n\nUser: hi"

    def test_server_error_is_reported(self, ollama: HTTPServer):
        ollama.RequestHandlerClass.status = 500

        with pytest.raises(LLMClientError, match=r"Ollama API error \(500\).*boom"):
            LLMClient.generate_text("ollama:llama3", "hi")


@pytest.fixture
def cache(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Provide the optional ``cache`` module the client looks for."""
    stored: dict[str, str] = {}
    module = types.ModuleType("cache")
    module.get_cached_response = lambda model, prompt, system, **_: stored.get(prompt)
    module.cache_response = lambda model, prompt, result, system, **_: (
        stored.__setitem__(prompt, result)
    )
    monkeypatch.setitem(sys.modules, "cache", module)
    monkeypatch.setenv("PROMPTS_CACHE_ENABLED", "1")
    return stored


class TestResponseCache:
    def test_a_repeat_is_answered_from_the_cache(
        self, cache: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ):
        replies = iter(["first", "second"])
        monkeypatch.setattr(
            "tools.llm.provider_adapters.call_github_models",
            lambda *_: next(replies),
        )

        assert LLMClient.generate_text("gh:m", "q") == "first"
        assert LLMClient.generate_text("gh:m", "q") == "first"

    def test_a_failed_call_is_not_cached(
        self, cache: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ):
        def fail(*_):
            raise ConnectionError("network down")

        monkeypatch.setattr("tools.llm.provider_adapters.call_github_models", fail)

        with pytest.raises(LLMClientError):
            LLMClient.generate_text("gh:m", "q")

        assert cache == {}

    def test_an_empty_reply_is_not_cached(
        self, cache: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(
            "tools.llm.provider_adapters.call_github_models", lambda *_: ""
        )

        assert LLMClient.generate_text("gh:m", "q") == ""
        assert cache == {}

    def test_a_failed_cache_write_still_returns_the_reply(
        self, cache: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ):
        def disk_full(*_args, **_options):
            raise OSError("disk full")

        monkeypatch.setattr(sys.modules["cache"], "cache_response", disk_full)
        monkeypatch.setattr(
            "tools.llm.provider_adapters.call_github_models", lambda *_: "reply"
        )

        assert LLMClient.generate_text("gh:m", "q") == "reply"


class TestStrictWeightVerification:
    def test_operational_verifier_error_blocks_load_in_strict_mode(
        self, monkeypatch, tmp_path
    ):
        from tools.llm import provider_adapters as pa

        def _boom(path):
            raise PermissionError("unreadable trust file")

        monkeypatch.setattr(
            "agentic_v2.models.weight_integrity.verify_model_weights", _boom
        )
        monkeypatch.delenv("AGENTIC_STRICT_MODEL_VERIFY", raising=False)
        pa._verify_local_model_weights(tmp_path)  # non-strict: logs, continues
        monkeypatch.setenv("AGENTIC_STRICT_MODEL_VERIFY", "1")
        with pytest.raises(RuntimeError, match="strict mode"):
            pa._verify_local_model_weights(tmp_path)

    def test_unresolved_local_model_refused_in_strict_mode(self, monkeypatch):
        pytest.importorskip("tools.llm.local_model")
        from tools.llm import provider_adapters as pa

        monkeypatch.setenv("AGENTIC_STRICT_MODEL_VERIFY", "1")
        with pytest.raises(RuntimeError, match="unverified fallback"):
            pa.call_local(
                "local:phi4mini",
                "hi",
                None,
                local_models={"phi4mini": "spec"},
                resolve_model_path=lambda key: None,
            )
