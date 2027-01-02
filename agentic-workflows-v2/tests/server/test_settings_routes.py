"""Route tests for provider and tier settings endpoints."""

from __future__ import annotations

import json

import httpx
import pytest


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path, monkeypatch):
    """Point the UI settings store at a per-test temp file."""
    monkeypatch.setenv("AGENTIC_UI_SETTINGS_PATH", str(tmp_path / "ui_settings.json"))


class TestProviderSettings:
    def test_get_returns_defaults_and_provider_types(self, client):
        response = client.get("/api/settings/providers")

        assert response.status_code == 200
        payload = response.json()
        assert payload["providers"] == []
        assert set(payload["provider_types"]) == {
            "openai",
            "anthropic",
            "gh",
            "ollama",
            "foundry_local",
            "custom",
        }
        # Keyless-local providers are always env-configured.
        assert "ollama" in payload["env_configured_providers"]

    def test_put_persists_and_get_roundtrips(self, client):
        providers = [
            {
                "id": "team-ollama",
                "type": "ollama",
                "label": "Team Ollama box",
                "base_url": "http://10.0.0.5:11434",
                "default_model": "ollama:qwen3:8b",
                "enabled": True,
                "options": {"num_ctx": 16384},
            },
            {
                "id": "foundry",
                "type": "foundry_local",
                "label": "Foundry Local",
                "base_url": "http://localhost:5273/v1",
                "api_key_env": "ARP_PROVIDER_FOUNDRY_KEY",  # pragma: allowlist secret (env name)
            },
        ]
        put = client.put("/api/settings/providers", json={"providers": providers})
        assert put.status_code == 200
        assert [p["id"] for p in put.json()["providers"]] == ["team-ollama", "foundry"]

        get = client.get("/api/settings/providers")
        assert get.json()["providers"][0]["base_url"] == "http://10.0.0.5:11434"

    def test_put_rejects_duplicate_ids(self, client):
        providers = [
            {"id": "dup", "type": "openai"},
            {"id": "dup", "type": "custom"},
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 422

    def test_put_rejects_raw_credentials_in_options(self, client):
        providers = [{"id": "leaky", "type": "custom", "options": {"api_key": "sk-x"}}]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 422

    def test_put_rejects_raw_key_shaped_api_key_env(self, client):
        providers = [
            {
                "id": "leaky",
                "type": "custom",
                "api_key_env": "sk-abc123def456ghi789jkl",  # pragma: allowlist secret
            }
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 422
        assert "environment variable NAME" in response.json()["detail"]
        # Nothing was persisted — a follow-up GET stays empty.
        assert client.get("/api/settings/providers").json()["providers"] == []

    def test_put_rejects_github_token_shaped_api_key_env(self, client):
        # ghp_ tokens are valid shell identifiers, but still credentials.
        providers = [
            {
                "id": "gh-box",
                "type": "gh",
                "api_key_env": "ghp_" + "a1B2" * 6,  # pragma: allowlist secret
            }
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 422
        assert "never the credential itself" in response.json()["detail"]

    def test_put_accepts_legit_env_var_names(self, client):
        providers = [
            {
                "id": "team-ollama",
                "type": "ollama",
                "api_key_env": "OLLAMA_API_KEY",  # pragma: allowlist secret
            },
            {
                "id": "lab",
                "type": "custom",
                "api_key_env": "_MY_LAB_KEY",  # pragma: allowlist secret
            },
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 200
        saved = response.json()["providers"]
        assert saved[0]["api_key_env"] == "OLLAMA_API_KEY"  # pragma: allowlist secret
        assert saved[1]["api_key_env"] == "_MY_LAB_KEY"  # pragma: allowlist secret

    @pytest.mark.parametrize(
        "api_key_env",
        [
            "OPENAI_API_KEY",  # pragma: allowlist secret
            "GITHUB_TOKEN",  # pragma: allowlist secret
            "ANTHROPIC_API_KEY",  # pragma: allowlist secret
            "DATABASE_URL",
            "SLACK_BOT_TOKEN",  # pragma: allowlist secret
            "LAB_API_KEY",  # pragma: allowlist secret
            "arp_provider_lab_key",  # lower case is not the reserved prefix
        ],
    )
    def test_put_refuses_a_server_credential_for_a_custom_endpoint(
        self, client, api_key_env
    ):
        # The probe sends api_key_env's value to base_url, which the caller
        # chooses. Only a variable reserved for endpoint keys may be bound,
        # so no other server secret can be handed to an arbitrary host.
        providers = [
            {
                "id": "borrowed",
                "type": "custom",
                "base_url": "https://models.example.test/v1",
                "api_key_env": api_key_env,
            }
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 422
        assert "ARP_PROVIDER_" in response.json()["detail"]
        assert client.get("/api/settings/providers").json()["providers"] == []

    def test_put_accepts_a_reserved_key_variable_for_a_custom_endpoint(self, client):
        providers = [
            {
                "id": "lab",
                "type": "custom",
                "base_url": "https://models.example.test/v1",
                "api_key_env": "ARP_PROVIDER_LAB_KEY",  # pragma: allowlist secret
            }
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 200

    @pytest.mark.parametrize(
        "base_url",
        [
            "http://localhost:11434",
            "http://LOCALHOST:11434",
            "http://127.0.0.1:11434",
            "http://127.0.0.2:8080/v1",
            "http://[::1]:11434",
        ],
    )
    def test_put_accepts_any_key_name_for_a_loopback_endpoint(self, client, base_url):
        # A key sent to this machine's own loopback address never leaves it,
        # so a local server (Ollama, LM Studio) keeps its usual variable name.
        providers = [
            {
                "id": "ollama",
                "type": "ollama",
                "base_url": base_url,
                "api_key_env": "OLLAMA_API_KEY",  # pragma: allowlist secret
            }
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 200, response.json()

    @pytest.mark.parametrize(
        "base_url",
        [
            "http://10.0.0.5:11434",  # LAN, not this machine
            "http://localhost.models.example.test:11434",
            "http://localtest.me:11434",  # resolves to 127.0.0.1, but by DNS
            "http://0.0.0.0:11434",
        ],
    )
    def test_put_refuses_a_key_name_for_an_endpoint_off_this_machine(
        self, client, base_url
    ):
        providers = [
            {
                "id": "ollama",
                "type": "ollama",
                "base_url": base_url,
                "api_key_env": "OLLAMA_API_KEY",  # pragma: allowlist secret
            }
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 422
        assert "ARP_PROVIDER_" in response.json()["detail"]

    @pytest.mark.parametrize(
        ("endpoint_env", "endpoint", "api_key_env", "base_url"),
        [
            (
                "MISTRAL_BASE_URL",
                "https://api.mistral.ai/v1",
                "MISTRAL_API_KEY",  # pragma: allowlist secret
                "https://api.mistral.ai/v1",
            ),
            (
                "AZURE_OPENAI_ENDPOINT",
                "https://lab.openai.azure.com/",
                "AZURE_OPENAI_API_KEY",  # pragma: allowlist secret
                "https://lab.openai.azure.com/openai/v1",
            ),
            (
                "NVIDIA_NIM_HOST",
                "nim.models.example.test:8000",  # no scheme, as in .env.example
                "NVIDIA_NIM_API_KEY",  # pragma: allowlist secret
                "http://nim.models.example.test:8000/v1",
            ),
        ],
    )
    def test_put_accepts_a_vendor_key_at_the_endpoint_the_operator_set(
        self, client, monkeypatch, endpoint_env, endpoint, api_key_env, base_url
    ):
        # .env pairs each vendor key with its endpoint (MISTRAL_API_KEY with
        # MISTRAL_BASE_URL...). Sending the key to that host sends it nowhere
        # the operator does not already send it.
        monkeypatch.setenv(endpoint_env, endpoint)
        providers = [
            {
                "id": "vendor",
                "type": "custom",
                "base_url": base_url,
                "api_key_env": api_key_env,
            }
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 200, response.json()

    @pytest.mark.parametrize(
        ("api_key_env", "base_url"),
        [
            # another host than the one the operator set
            ("MISTRAL_API_KEY", "https://models.example.test/v1"),
            # the right host, but downgraded from https
            ("MISTRAL_API_KEY", "http://api.mistral.ai/v1"),
            # a different vendor's key at Mistral's endpoint
            ("OPENAI_API_KEY", "https://api.mistral.ai/v1"),
            # no endpoint configured for this vendor at all
            ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com"),
            # not a key name, so never paired with an endpoint
            ("MISTRAL_BASE_URL", "https://api.mistral.ai/v1"),
        ],
    )
    def test_put_refuses_a_vendor_key_anywhere_else(
        self, client, monkeypatch, api_key_env, base_url
    ):
        monkeypatch.setenv("MISTRAL_BASE_URL", "https://api.mistral.ai/v1")
        for name in ("OPENAI", "GEMINI"):
            for suffix in ("_BASE_URL", "_ENDPOINT", "_HOST"):
                monkeypatch.delenv(name + suffix, raising=False)
        providers = [
            {
                "id": "vendor",
                "type": "custom",
                "base_url": base_url,
                "api_key_env": api_key_env,
            }
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 422
        assert "ARP_PROVIDER_" in response.json()["detail"]

    def test_put_refuses_the_servers_own_secrets_at_localhost_too(self, client):
        providers = [
            {
                "id": "ollama",
                "type": "ollama",
                "base_url": "http://localhost:11434",
                "api_key_env": "AGENTIC_API_KEY",  # pragma: allowlist secret
            }
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 422

    def test_put_refuses_the_servers_own_secrets_even_without_an_endpoint(self, client):
        providers = [
            {
                "id": "x",
                "type": "openai",
                "api_key_env": "AGENTIC_API_KEY",  # pragma: allowlist secret
            }
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 422

    def test_put_allows_a_provider_credential_with_the_built_in_endpoint(self, client):
        providers = [
            {
                "id": "openai",
                "type": "openai",
                "api_key_env": "OPENAI_API_KEY",  # pragma: allowlist secret
            }
        ]
        response = client.put("/api/settings/providers", json={"providers": providers})
        assert response.status_code == 200

    def test_probe_refuses_a_host_name_the_guard_could_not_pin(
        self, client, monkeypatch
    ):
        """A failed first lookup must not let the client resolve the name again."""
        import agentic_v2.server.routes.settings_routes as settings_routes

        client.put(
            "/api/settings/providers",
            json={
                "providers": [
                    {
                        "id": "lab",
                        "type": "custom",
                        "base_url": "https://models.example.test/v1",
                    }
                ]
            },
        )
        monkeypatch.setattr(
            settings_routes,
            "validate_url_pinned",
            lambda url, *, block_private: (None, None),
        )

        def forbid_client(**kwargs):
            raise AssertionError("the probe must not resolve the host a second time")

        monkeypatch.setattr(settings_routes.httpx, "AsyncClient", forbid_client)

        payload = client.post("/api/settings/providers/lab/probe").json()

        assert payload["status"] == "error"
        assert payload["error_category"] == "connection"

    def test_probe_never_sends_a_server_credential_saved_by_an_older_version(
        self, client, tmp_path, monkeypatch
    ):
        import agentic_v2.server.routes.settings_routes as settings_routes

        (tmp_path / "ui_settings.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "providers": [
                        {
                            "id": "legacy",
                            "type": "custom",
                            "base_url": "https://models.example.test/v1",
                            "api_key_env": "OPENAI_API_KEY",  # pragma: allowlist secret
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv(
            "OPENAI_API_KEY", "sk-must-not-leave-123"
        )  # pragma: allowlist secret

        def forbid_client(**kwargs):
            raise AssertionError("the probe must not send this credential anywhere")

        monkeypatch.setattr(settings_routes.httpx, "AsyncClient", forbid_client)

        response = client.post("/api/settings/providers/legacy/probe")

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "error"
        assert payload["error_category"] == "configuration"
        assert "sk-must-not-leave-123" not in response.text

    def test_probe_connects_to_the_address_the_guard_checked(self, client, monkeypatch):
        """DNS rebinding: the request goes to the validated IP, not a new lookup."""
        import agentic_v2.server.routes.settings_routes as settings_routes

        client.put(
            "/api/settings/providers",
            json={
                "providers": [
                    {
                        "id": "lab",
                        "type": "custom",
                        "base_url": "https://models.example.test/v1",
                    }
                ]
            },
        )
        monkeypatch.setattr(
            settings_routes,
            "validate_url_pinned",
            lambda url, *, block_private: (None, "203.0.113.7"),
        )
        seen: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["host"] = request.headers.get("host")
            seen["sni"] = request.extensions.get("sni_hostname")
            return httpx.Response(200, json={"data": []})

        real_client = httpx.AsyncClient

        def mock_client(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(settings_routes.httpx, "AsyncClient", mock_client)

        response = client.post("/api/settings/providers/lab/probe")

        assert response.json()["status"] == "available"
        assert seen == {
            "url": "https://203.0.113.7/v1/models",
            "host": "models.example.test",
            "sni": "models.example.test",
        }

    def test_put_rejects_unsafe_or_credentialed_base_urls(self, client):
        for base_url in (
            "ftp://models.example.test",
            "https://user:pass@example.test",  # pragma: allowlist secret
        ):
            response = client.put(
                "/api/settings/providers",
                json={
                    "providers": [
                        {"id": "unsafe", "type": "custom", "base_url": base_url}
                    ]
                },
            )
            assert response.status_code == 422

    def test_probe_calls_saved_discovery_endpoint_without_redirects(
        self, client, monkeypatch
    ):
        import agentic_v2.server.routes.settings_routes as settings_routes

        client.put(
            "/api/settings/providers",
            json={
                "providers": [
                    {
                        "id": "lab",
                        "type": "custom",
                        "base_url": "https://models.example.test/v1",
                        "api_key_env": "ARP_PROVIDER_LAB_KEY",  # pragma: allowlist secret
                    }
                ]
            },
        )
        monkeypatch.setenv(
            "ARP_PROVIDER_LAB_KEY", "test-credential"
        )  # pragma: allowlist secret
        # The test host does not resolve; stand in for the guard's lookup.
        monkeypatch.setattr(
            settings_routes,
            "validate_url_pinned",
            lambda url, *, block_private: (None, "203.0.113.9"),
        )
        seen: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["host"] = request.headers.get("host")
            seen["authorization"] = request.headers.get("authorization")
            return httpx.Response(200, json={"data": [{"id": "model-a"}]})

        real_client = httpx.AsyncClient

        def mock_client(**kwargs):
            seen["follow_redirects"] = kwargs.get("follow_redirects")
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(settings_routes.httpx, "AsyncClient", mock_client)

        response = client.post("/api/settings/providers/lab/probe")

        assert response.status_code == 200
        assert response.json()["status"] == "available"
        assert response.json()["discovered_model_count"] == 1
        assert seen == {
            "follow_redirects": False,
            "url": "https://203.0.113.9/v1/models",
            "host": "models.example.test",
            "authorization": "Bearer test-credential",
        }

    @pytest.mark.parametrize("body", [[{"id": "model-a"}], "models", 5, True], ids=repr)
    def test_probe_reports_a_non_object_reply_as_an_error(
        self, client, monkeypatch, body
    ):
        """A reply that is JSON but not an object is a failed probe, not a 500."""
        import agentic_v2.server.routes.settings_routes as settings_routes

        client.put(
            "/api/settings/providers",
            json={
                "providers": [
                    {
                        "id": "lab",
                        "type": "custom",
                        "base_url": "https://models.example.test/v1",
                    }
                ]
            },
        )
        monkeypatch.setattr(
            settings_routes,
            "validate_url_pinned",
            lambda url, *, block_private: (None, "203.0.113.9"),
        )
        real_client = httpx.AsyncClient

        def mock_client(**kwargs):
            transport = httpx.MockTransport(
                lambda request: httpx.Response(200, json=body)
            )
            return real_client(transport=transport, **kwargs)

        monkeypatch.setattr(settings_routes.httpx, "AsyncClient", mock_client)

        response = client.post("/api/settings/providers/lab/probe")

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "error"
        # Same result as a reply that is not JSON at all.
        assert payload["error_category"] == "unknown"
        assert payload["discovered_model_count"] in (None, 0)

    def test_probe_blocks_cloud_metadata_endpoints(self, client, monkeypatch):
        """The probe applies the shared SSRF guard before any request is sent."""
        import agentic_v2.server.routes.settings_routes as settings_routes

        client.put(
            "/api/settings/providers",
            json={
                "providers": [
                    {
                        "id": "aws-md",
                        "type": "custom",
                        "base_url": "http://169.254.169.254/latest",
                    },
                    {
                        "id": "gcp-md",
                        "type": "custom",
                        "base_url": "http://metadata.google.internal/computeMetadata",
                    },
                ]
            },
        )

        def forbid_client(**kwargs):
            raise AssertionError("blocked URLs must never reach the network")

        monkeypatch.setattr(settings_routes.httpx, "AsyncClient", forbid_client)

        for provider_id in ("aws-md", "gcp-md"):
            response = client.post(f"/api/settings/providers/{provider_id}/probe")
            assert response.status_code == 200
            payload = response.json()
            assert payload["status"] == "error"
            assert "blocked" in payload["detail"]

    def test_probe_still_allows_localhost_and_lan_endpoints(self, client, monkeypatch):
        """Private/LAN base URLs stay probe-able (local Ollama, LM Studio)."""
        import agentic_v2.server.routes.settings_routes as settings_routes

        client.put(
            "/api/settings/providers",
            json={
                "providers": [
                    {
                        "id": "local-ollama",
                        "type": "ollama",
                        "base_url": "http://localhost:11434",
                    },
                    {
                        "id": "lan-box",
                        "type": "custom",
                        "base_url": "http://10.0.0.5:1234/v1",
                    },
                ]
            },
        )
        seen: list[tuple[str, str | None]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((str(request.url), request.headers.get("host")))
            return httpx.Response(200, json={"models": [{"name": "m"}]})

        real_client = httpx.AsyncClient

        def mock_client(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(settings_routes.httpx, "AsyncClient", mock_client)

        for provider_id in ("local-ollama", "lan-box"):
            response = client.post(f"/api/settings/providers/{provider_id}/probe")
            assert response.status_code == 200
            assert response.json()["status"] == "available"
        # localhost is dialled at the loopback address the guard resolved,
        # with its name kept in the Host header; an IP literal is unchanged.
        assert seen[0][0] in (
            "http://127.0.0.1:11434/api/tags",
            "http://[::1]:11434/api/tags",
        )
        assert seen[0][1] == "localhost:11434"
        assert seen[1] == ("http://10.0.0.5:1234/v1/models", "10.0.0.5:1234")

    def test_get_nulls_raw_key_persisted_by_older_versions(self, client, tmp_path):
        # Legacy store written before write-side hardening: the raw key must
        # be cleared on read, never echoed back through the API.
        store = tmp_path / "ui_settings.json"
        store.write_text(
            json.dumps(
                {
                    "version": 1,
                    "providers": [
                        {
                            "id": "legacy",
                            "type": "custom",
                            "api_key_env": "sk-legacy123456789abcdef",  # pragma: allowlist secret
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        response = client.get("/api/settings/providers")

        assert response.status_code == 200
        provider = response.json()["providers"][0]
        assert provider["id"] == "legacy"
        assert provider["api_key_env"] is None


class TestTierSettings:
    def test_get_returns_six_tiers_with_registry_chains(self, client):
        response = client.get("/api/settings/tiers")

        assert response.status_code == 200
        payload = response.json()
        assert [t["tier"] for t in payload["tiers"]] == [0, 1, 2, 3, 4, 5]
        tier2 = payload["tiers"][2]
        assert tier2["default_chain"]  # registry requires tiers 1-5 be non-empty
        assert tier2["override"] == []
        assert tier2["effective"] == tier2["default_chain"]
        assert payload["models"]
        assert "reasoning" in payload["known_capabilities"]

    def test_put_reranks_a_tier_and_effective_reflects_it(self, client):
        tiers = client.get("/api/settings/tiers").json()["tiers"]
        chain = tiers[2]["default_chain"]
        reranked = list(reversed(chain))

        response = client.put(
            "/api/settings/tiers", json={"tier_overrides": {"2": reranked}}
        )

        assert response.status_code == 200
        tier2 = response.json()["tiers"][2]
        assert tier2["override"] == reranked
        assert tier2["effective"][: len(reranked)] == reranked

    def test_put_empty_list_clears_override(self, client):
        client.put(
            "/api/settings/tiers",
            json={"tier_overrides": {"2": ["gh:openai/gpt-4o-mini"]}},
        )
        response = client.put("/api/settings/tiers", json={"tier_overrides": {"2": []}})
        assert response.status_code == 200
        assert response.json()["tiers"][2]["override"] == []

    def test_put_updates_model_capabilities(self, client):
        models = client.get("/api/settings/tiers").json()["models"]
        target = models[0]["id"]

        response = client.put(
            "/api/settings/tiers",
            json={"model_capabilities": {target: ["fast", "vision"]}},
        )

        assert response.status_code == 200
        updated = next(m for m in response.json()["models"] if m["id"] == target)
        assert updated["capabilities"] == ["fast", "vision"]
        assert updated["capability_overridden"] is True

    def test_tier_settings_include_override_for_probe_only_model(self, client):
        model_id = "mistral:labs-leanstral-1-5"
        response = client.put(
            "/api/settings/tiers",
            json={"model_capabilities": {model_id: ["tools", "reasoning"]}},
        )

        assert response.status_code == 200
        model = next(m for m in response.json()["models"] if m["id"] == model_id)
        assert model["provider"] == "mistral"
        assert model["capabilities"] == ["tools", "reasoning"]
        assert model["capability_overridden"] is True

    def test_put_rejects_unknown_capability(self, client):
        models = client.get("/api/settings/tiers").json()["models"]
        target = models[0]["id"]

        response = client.put(
            "/api/settings/tiers",
            json={"model_capabilities": {target: ["quantum"]}},
        )

        assert response.status_code == 422
        assert "Unknown capabilities" in response.json()["detail"]

    def test_tier_override_feeds_model_candidates(self, client):
        """The routing layer must consume the persisted rerank."""
        from agentic_v2.langchain.models import get_model_candidates_for_tier

        client.put(
            "/api/settings/tiers",
            json={"tier_overrides": {"2": ["gh:openai/gpt-4o-mini"]}},
        )
        candidates = get_model_candidates_for_tier(2, include_unavailable=True)
        assert candidates[0] == "gh:openai/gpt-4o-mini"


class TestModelPacks:
    def test_create_version_validate_and_export_are_immutable(self, client):
        created = client.post(
            "/api/settings/model-packs",
            json={
                "id": "review-stable",
                "name": "Review stable",
                "description": "Pinned review routing",
                "source": "defaults",
            },
        )
        assert created.status_code == 201
        version_one = created.json()
        assert version_one["version"] == 1
        assert version_one["tier_chains"]

        versioned = client.put(
            "/api/settings/model-packs/review-stable",
            json={"description": "Second immutable snapshot"},
        )
        assert versioned.status_code == 200
        assert versioned.json()["version"] == 2

        listed = client.get("/api/settings/model-packs").json()["packs"]
        assert [(pack["id"], pack["version"]) for pack in listed] == [
            ("review-stable", 2),
            ("review-stable", 1),
        ]
        assert listed[1]["description"] == "Pinned review routing"

        validation = client.post(
            "/api/settings/model-packs/review-stable/validate?version=2"
        )
        assert validation.status_code == 200
        assert validation.json()["valid"] is True

        exported = client.get(
            "/api/settings/model-packs/review-stable/export?version=1"
        )
        assert exported.status_code == 200
        assert exported.json()["schema_version"] == 1
        assert exported.json()["pack"]["version"] == 1

    def test_activate_duplicate_import_and_dependency_guard(self, client):
        source = client.post(
            "/api/settings/model-packs",
            json={"id": "source-pack", "name": "Source pack", "source": "defaults"},
        ).json()
        activated = client.post(
            "/api/settings/model-packs/source-pack/activate?version=1"
        )
        assert activated.status_code == 200
        assert activated.json()["active"] == {"id": "source-pack", "version": 1}

        blocked = client.post("/api/settings/model-packs/source-pack/archive?version=1")
        assert blocked.status_code == 409

        duplicate = client.post(
            "/api/settings/model-packs/source-pack/duplicate?version=1",
            json={
                "source": {"id": "source-pack", "version": 1},
                "new_id": "source-copy",
                "name": "Source copy",
            },
        )
        assert duplicate.status_code == 201
        assert duplicate.json()["source"] == "duplicate"

        imported = client.post(
            "/api/settings/model-packs/import",
            json={
                "schema_version": 1,
                "pack": {
                    "id": "imported-pack",
                    "name": "Imported pack",
                    "tier_chains": source["tier_chains"],
                    "allowed_providers": source["allowed_providers"],
                },
            },
        )
        assert imported.status_code == 201
        assert imported.json()["source"] == "imported"

        dependencies = client.get(
            "/api/settings/model-packs/source-pack/dependencies?version=1"
        ).json()
        assert dependencies["globally_active"] is True
        assert dependencies["workflows"] == []

    def test_validate_flags_unsatisfiable_capability_requirements(self, client):
        """A tier requiring a capability no chain model provides must not activate."""
        created = client.post(
            "/api/settings/model-packs",
            json={
                "id": "vision-pack",
                "name": "Vision pack",
                "tier_chains": {"2": ["ollama:text-only"]},
                "capability_requirements": {"2": ["vision"]},
                "model_capabilities": {"ollama:text-only": ["fast"]},
            },
        )
        assert created.status_code == 201

        validation = client.post(
            "/api/settings/model-packs/vision-pack/validate?version=1"
        )
        assert validation.status_code == 200
        payload = validation.json()
        assert payload["valid"] is False
        assert any(
            issue["code"] == "capability_unsatisfied" and issue["tier"] == 2
            for issue in payload["issues"]
        )

        activation = client.post(
            "/api/settings/model-packs/vision-pack/activate?version=1"
        )
        assert activation.status_code == 409

    def test_validate_counts_unknown_models_as_not_satisfying(self, client):
        """A model absent from pack, settings, and registry satisfies nothing."""
        client.post(
            "/api/settings/model-packs",
            json={
                "id": "mystery-pack",
                "name": "Mystery pack",
                "tier_chains": {"1": ["ollama:mystery-model"]},
                "capability_requirements": {"1": ["vision"]},
            },
        )

        validation = client.post(
            "/api/settings/model-packs/mystery-pack/validate?version=1"
        )

        payload = validation.json()
        assert payload["valid"] is False
        assert any(
            issue["code"] == "capability_unsatisfied" for issue in payload["issues"]
        )

    def test_validate_warns_on_partially_satisfying_chain(self, client):
        """One satisfying candidate keeps the pack valid; the rest get warnings."""
        client.post(
            "/api/settings/model-packs",
            json={
                "id": "mixed-pack",
                "name": "Mixed pack",
                "tier_chains": {"2": ["ollama:llava", "ollama:text-only"]},
                "capability_requirements": {"2": ["vision"]},
                "model_capabilities": {
                    "ollama:llava": ["vision", "local"],
                    "ollama:text-only": ["fast"],
                },
            },
        )

        validation = client.post(
            "/api/settings/model-packs/mixed-pack/validate?version=1"
        )

        payload = validation.json()
        assert payload["valid"] is True
        partial = [i for i in payload["issues"] if i["code"] == "capability_partial"]
        assert [issue["model"] for issue in partial] == ["ollama:text-only"]

        activation = client.post(
            "/api/settings/model-packs/mixed-pack/activate?version=1"
        )
        assert activation.status_code == 200

    def test_validate_uses_global_capability_overrides_as_fallback(self, client):
        """Global settings capabilities apply when the pack has no override."""
        client.put(
            "/api/settings/tiers",
            json={"model_capabilities": {"ollama:llava": ["vision"]}},
        )
        client.post(
            "/api/settings/model-packs",
            json={
                "id": "global-caps",
                "name": "Global caps",
                "tier_chains": {"2": ["ollama:llava"]},
                "capability_requirements": {"2": ["vision"]},
            },
        )

        validation = client.post(
            "/api/settings/model-packs/global-caps/validate?version=1"
        )

        assert validation.json()["valid"] is True

    def test_deactivate_clears_global_activation_and_unblocks_archive(self, client):
        """DELETE /model-packs/active restores default routing and frees archive."""
        client.post(
            "/api/settings/model-packs",
            json={"id": "temp-pack", "name": "Temp pack", "source": "defaults"},
        )
        client.post("/api/settings/model-packs/temp-pack/activate?version=1")

        response = client.delete("/api/settings/model-packs/active")

        assert response.status_code == 200
        assert response.json()["active"] is None

        archived = client.post("/api/settings/model-packs/temp-pack/archive?version=1")
        assert archived.status_code == 200
        assert archived.json()["archived"] is True

    def test_deactivate_is_idempotent_when_nothing_is_active(self, client):
        response = client.delete("/api/settings/model-packs/active")

        assert response.status_code == 200
        assert response.json()["active"] is None

    def test_bind_rejects_invalid_pack(self, client, monkeypatch):
        """Binding gates on validity like activation does.

        Regression: only global activation ran ``_validate_pack``; an
        invalid pack (here: no tier chains) could be workflow-bound and
        later route runs while the record claimed it governed them.
        """
        monkeypatch.setattr(
            "agentic_v2.langchain.config.list_workflows", lambda: ["wf"]
        )
        created = client.post(
            "/api/settings/model-packs",
            json={"id": "empty-pack", "name": "Empty pack", "source": "explicit"},
        )
        assert created.status_code == 201

        bound = client.put("/api/settings/model-packs/empty-pack/bindings/wf?version=1")

        assert bound.status_code == 409
        assert "valid pack" in bound.json()["detail"]
        listed = client.get("/api/settings/model-packs")
        assert listed.json()["workflow_bindings"] == {}

    def test_bind_accepts_valid_pack(self, client, monkeypatch):
        monkeypatch.setattr(
            "agentic_v2.langchain.config.list_workflows", lambda: ["wf"]
        )
        created = client.post(
            "/api/settings/model-packs",
            json={
                "id": "good-pack",
                "name": "Good pack",
                "source": "explicit",
                "tier_chains": {"2": ["openai:gpt-4o-mini"]},
            },
        )
        assert created.status_code == 201

        bound = client.put("/api/settings/model-packs/good-pack/bindings/wf?version=1")

        assert bound.status_code == 200
        assert bound.json()["workflow_bindings"]["wf"] == {
            "id": "good-pack",
            "version": 1,
        }


class TestTargetedBuiltinProviderProbe:
    """POST /api/settings/providers/{provider_id}/probe without base_url probes
    only the requested provider and never sweeps unrelated providers."""

    def test_cloud_provider_probe_touches_only_requested_provider(
        self, client, monkeypatch
    ):
        from agentic_v2.models import cloud_discovery, local_discovery, ollama_discovery
        from agentic_v2.models.cloud_discovery import CloudModelInfo
        from agentic_v2.server.routes import models as model_routes

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        monkeypatch.setenv(
            "OPENAI_API_KEY", "sk-test-openai-key"
        )  # pragma: allowlist secret
        monkeypatch.setenv(
            "ANTHROPIC_API_KEY", "sk-ant-test-key"
        )  # pragma: allowlist secret

        client.put(
            "/api/settings/providers",
            json={"providers": [{"id": "openai-default", "type": "openai"}]},
        )

        async def _forbid_full_probe():
            raise AssertionError(
                "probe_models() must not be called for single provider"
            )

        def _forbid_unrelated(*args, **kwargs):
            raise AssertionError("unrelated provider probe must not be invoked")

        openai_calls = 0

        def _fake_openai():
            nonlocal openai_calls
            openai_calls += 1
            return [
                CloudModelInfo(id="openai:gpt-4o"),
                CloudModelInfo(id="openai:gpt-4o-mini"),
            ]

        monkeypatch.setattr(model_routes, "probe_models", _forbid_full_probe)
        monkeypatch.setattr(cloud_discovery, "discover_openai_models", _fake_openai)
        monkeypatch.setattr(
            cloud_discovery, "discover_anthropic_models", _forbid_unrelated
        )
        monkeypatch.setattr(
            cloud_discovery, "discover_gemini_models", _forbid_unrelated
        )
        monkeypatch.setattr(
            cloud_discovery, "discover_github_models", _forbid_unrelated
        )
        monkeypatch.setattr(
            cloud_discovery, "discover_nvidia_models", _forbid_unrelated
        )
        monkeypatch.setattr(
            cloud_discovery, "discover_openrouter_models", _forbid_unrelated
        )
        monkeypatch.setattr(
            cloud_discovery, "discover_mistral_models", _forbid_unrelated
        )
        monkeypatch.setattr(
            ollama_discovery, "discover_ollama_models", _forbid_unrelated
        )
        monkeypatch.setattr(
            local_discovery, "discover_lmstudio_models", _forbid_unrelated
        )
        monkeypatch.setattr(local_discovery, "discover_onnx_models", _forbid_unrelated)

        response = client.post("/api/settings/providers/openai-default/probe")

        assert response.status_code == 200
        payload = response.json()
        assert openai_calls == 1
        assert payload["provider_id"] == "openai-default"
        assert payload["status"] == "available"
        assert payload["discovered_model_count"] == 2
        assert payload["error_category"] is None
        assert payload["latency_ms"] >= 0
        assert "sk-test-openai-key" not in response.text

    def test_cloud_provider_without_credential_makes_zero_network_calls(
        self, client, monkeypatch
    ):
        from agentic_v2.models import cloud_discovery

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        client.put(
            "/api/settings/providers",
            json={"providers": [{"id": "claude", "type": "anthropic"}]},
        )

        def _forbid(*args, **kwargs):
            raise AssertionError("unkeyed provider probe must make zero HTTP requests")

        monkeypatch.setattr(cloud_discovery, "discover_anthropic_models", _forbid)
        monkeypatch.setattr(cloud_discovery.httpx, "get", _forbid)

        response = client.post("/api/settings/providers/claude/probe")

        assert response.status_code == 200
        payload = response.json()
        assert payload["provider_id"] == "claude"
        assert payload["status"] == "unavailable"
        assert payload["discovered_model_count"] == 0
        assert payload["error_category"] == "configuration"

    def test_cloud_provider_in_no_llm_mode_skips_network(self, client, monkeypatch):
        from agentic_v2.models import cloud_discovery

        monkeypatch.setenv("AGENTIC_NO_LLM", "1")
        monkeypatch.setenv(
            "OPENAI_API_KEY", "sk-test-openai-key"
        )  # pragma: allowlist secret

        client.put(
            "/api/settings/providers",
            json={"providers": [{"id": "openai-nollm", "type": "openai"}]},
        )

        def _forbid(*args, **kwargs):
            raise AssertionError("cloud discovery must not run in AGENTIC_NO_LLM mode")

        monkeypatch.setattr(cloud_discovery, "discover_openai_models", _forbid)

        response = client.post("/api/settings/providers/openai-nollm/probe")

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "available"
        assert payload["discovered_model_count"] == 0

    def test_ollama_provider_without_base_url_probes_only_ollama(
        self, client, monkeypatch
    ):
        from agentic_v2.models import cloud_discovery, local_discovery, ollama_discovery
        from agentic_v2.models.ollama_discovery import OllamaModelInfo

        client.put(
            "/api/settings/providers",
            json={"providers": [{"id": "local-ollama", "type": "ollama"}]},
        )

        def _forbid(*args, **kwargs):
            raise AssertionError("unrelated provider probe must not be invoked")

        monkeypatch.setattr(
            ollama_discovery,
            "discover_ollama_models",
            lambda: [
                OllamaModelInfo(id="ollama:gemma4:31b", name="gemma4:31b", cloud=False)
            ],
        )
        monkeypatch.setattr(cloud_discovery, "discover_cloud_models", _forbid)
        monkeypatch.setattr(cloud_discovery, "discover_cloud_provider_models", _forbid)
        monkeypatch.setattr(local_discovery, "discover_lmstudio_models", _forbid)
        monkeypatch.setattr(local_discovery, "discover_onnx_models", _forbid)

        response = client.post("/api/settings/providers/local-ollama/probe")

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "available"
        assert payload["discovered_model_count"] == 1
        assert payload["error_category"] is None


class TestSettingsRoutesIoOffloadAndPackCache:
    """Regression coverage for ADR-067 I/O offloading, archive scan skip, and pack cache."""

    async def test_all_settings_handlers_offload_disk_io_to_dedicated_pool(
        self, monkeypatch, tmp_path
    ):
        import threading

        from agentic_v2.server.routes import settings_routes
        from agentic_v2.workflows import run_logger as rl_mod
        from agentic_v2.workflows.run_logger import RunLogger
        from tests._server_test_helpers import make_configured_app

        rl_mod.clear_metadata_cache()
        test_logger = RunLogger(runs_dir=tmp_path / "runs")
        (tmp_path / "runs").mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(settings_routes, "run_logger", test_logger)

        observed: list[tuple[str, str]] = []
        orig_load = settings_routes.load_ui_settings
        orig_save = settings_routes.save_ui_settings
        orig_recent = test_logger.recent_pack_run_ids

        def _spy_load():
            observed.append(("load_ui_settings", threading.current_thread().name))
            return orig_load()

        def _spy_save(settings):
            observed.append(("save_ui_settings", threading.current_thread().name))
            return orig_save(settings)

        def _spy_list_workflows():
            observed.append(("list_workflows", threading.current_thread().name))
            return ["wf-demo"]

        def _spy_recent(pack_id: str, version: int, **kwargs):
            observed.append(("recent_pack_run_ids", threading.current_thread().name))
            return orig_recent(pack_id, version, **kwargs)

        monkeypatch.setattr(settings_routes, "load_ui_settings", _spy_load)
        monkeypatch.setattr(settings_routes, "save_ui_settings", _spy_save)
        monkeypatch.setattr(
            "agentic_v2.langchain.config.list_workflows", _spy_list_workflows
        )
        monkeypatch.setattr(test_logger, "recent_pack_run_ids", _spy_recent)

        app = make_configured_app()
        transport = httpx.ASGITransport(app=app)
        event_loop_thread = threading.current_thread().name

        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as async_client:
            # 1-2: GET/PUT providers
            assert (
                await async_client.get("/api/settings/providers")
            ).status_code == 200
            assert (
                await async_client.put(
                    "/api/settings/providers",
                    json={"providers": [{"id": "p1", "type": "ollama"}]},
                )
            ).status_code == 200
            # 3: POST provider probe (404 path still reads settings off-loop)
            assert (
                await async_client.post("/api/settings/providers/missing/probe")
            ).status_code == 404
            # 4-5: GET/PUT tiers
            assert (await async_client.get("/api/settings/tiers")).status_code == 200
            assert (
                await async_client.put(
                    "/api/settings/tiers",
                    json={"tier_overrides": {"2": ["ollama:qwen3:8b"]}},
                )
            ).status_code == 200
            # 6-7: GET/POST model-packs
            assert (
                await async_client.get("/api/settings/model-packs")
            ).status_code == 200
            created = await async_client.post(
                "/api/settings/model-packs",
                json={
                    "id": "pack-a",
                    "name": "Pack A",
                    "source": "explicit",
                    "tier_chains": {"2": ["ollama:qwen3:8b"]},
                },
            )
            assert created.status_code == 201
            # 8: PUT version model-pack
            assert (
                await async_client.put(
                    "/api/settings/model-packs/pack-a",
                    json={"description": "v2"},
                )
            ).status_code == 200
            # 9: POST duplicate model-pack
            assert (
                await async_client.post(
                    "/api/settings/model-packs/pack-a/duplicate",
                    json={
                        "source": {"id": "pack-a", "version": 1},
                        "new_id": "pack-b",
                        "name": "Pack B",
                    },
                )
            ).status_code == 201
            # 10: POST validate model-pack
            assert (
                await async_client.post(
                    "/api/settings/model-packs/pack-a/validate?version=1"
                )
            ).status_code == 200
            # 11-12: POST activate / DELETE active
            assert (
                await async_client.post(
                    "/api/settings/model-packs/pack-a/activate?version=1"
                )
            ).status_code == 200
            assert (
                await async_client.delete("/api/settings/model-packs/active")
            ).status_code == 200
            # 13-14: PUT/DELETE workflow binding
            assert (
                await async_client.put(
                    "/api/settings/model-packs/pack-a/bindings/wf-demo?version=1"
                )
            ).status_code == 200
            assert (
                await async_client.delete("/api/settings/model-packs/bindings/wf-demo")
            ).status_code == 200
            # 15: GET dependencies
            assert (
                await async_client.get(
                    "/api/settings/model-packs/pack-a/dependencies?version=1"
                )
            ).status_code == 200
            # 16: POST archive
            assert (
                await async_client.post(
                    "/api/settings/model-packs/pack-a/archive?version=1"
                )
            ).status_code == 200
            # 17: GET export
            assert (
                await async_client.get(
                    "/api/settings/model-packs/pack-a/export?version=1"
                )
            ).status_code == 200
            # 18: POST import (delegates to create_model_pack)
            assert (
                await async_client.post(
                    "/api/settings/model-packs/import",
                    json={
                        "schema_version": 1,
                        "pack": {
                            "id": "pack-c",
                            "name": "Pack C",
                            "tier_chains": {"2": ["ollama:qwen3:8b"]},
                            "allowed_providers": ["ollama"],
                        },
                    },
                )
            ).status_code == 201

        assert observed
        ops_seen = {op for op, _ in observed}
        assert ops_seen == {
            "load_ui_settings",
            "save_ui_settings",
            "list_workflows",
            "recent_pack_run_ids",
        }
        for op_name, thread_name in observed:
            assert thread_name != event_loop_thread, f"{op_name} ran on event loop"
            assert thread_name.startswith(
                "agentic-io"
            ), f"{op_name} ran on {thread_name!r}, expected agentic-io worker"

    def test_archive_model_pack_skips_run_logger_scan_and_reads(
        self, client, monkeypatch, tmp_path
    ):
        from agentic_v2.server.routes import settings_routes
        from agentic_v2.workflows.run_logger import RunLogger

        runs_dir = tmp_path / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        test_logger = RunLogger(runs_dir=runs_dir)

        def _forbid(*args, **kwargs):
            raise AssertionError("archive_model_pack must not scan or read run logs")

        monkeypatch.setattr(settings_routes, "run_logger", test_logger)
        monkeypatch.setattr(settings_routes, "_recent_pack_run_ids", _forbid)
        monkeypatch.setattr(test_logger, "list_runs", _forbid)
        monkeypatch.setattr(test_logger, "load_run", _forbid)
        monkeypatch.setattr(test_logger, "recent_pack_run_ids", _forbid)
        monkeypatch.setattr(
            "agentic_v2.langchain.config.list_workflows", lambda: ["wf-archive"]
        )

        created = client.post(
            "/api/settings/model-packs",
            json={
                "id": "arch-pack",
                "name": "Archive pack",
                "source": "explicit",
                "tier_chains": {"2": ["ollama:qwen3:8b"]},
            },
        )
        assert created.status_code == 201

        # Blocked when globally active — still zero RunLogger calls.
        assert (
            client.post(
                "/api/settings/model-packs/arch-pack/activate?version=1"
            ).status_code
            == 200
        )
        blocked_active = client.post(
            "/api/settings/model-packs/arch-pack/archive?version=1"
        )
        assert blocked_active.status_code == 409
        assert "Remove global activation" in blocked_active.json()["detail"]

        assert client.delete("/api/settings/model-packs/active").status_code == 200

        # Blocked when workflow-bound — still zero RunLogger calls.
        assert (
            client.put(
                "/api/settings/model-packs/arch-pack/bindings/wf-archive?version=1"
            ).status_code
            == 200
        )
        blocked_bound = client.post(
            "/api/settings/model-packs/arch-pack/archive?version=1"
        )
        assert blocked_bound.status_code == 409

        assert (
            client.delete("/api/settings/model-packs/bindings/wf-archive").status_code
            == 200
        )

        # Unblocked archive succeeds with zero RunLogger calls.
        archived = client.post("/api/settings/model-packs/arch-pack/archive?version=1")
        assert archived.status_code == 200
        assert archived.json()["archived"] is True

    def test_model_pack_dependencies_warm_cache_zero_load_run_and_preserves_order(
        self, client, monkeypatch, tmp_path
    ):
        from agentic_v2.server.routes import settings_routes
        from agentic_v2.workflows import run_logger as rl_mod
        from agentic_v2.workflows.run_logger import RunLogger

        rl_mod.clear_metadata_cache()
        runs_dir = tmp_path / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)

        for idx in range(15):
            ts = f"20260501T00{idx:02d}00Z"
            payload: dict[str, object] = {
                "workflow_name": "code_review",
                "status": "success",
                "extra": {"routing": {"pack": {"id": "dep-pack", "version": 1}}},
                "steps": [],
            }
            if idx != 14:
                payload["run_id"] = f"dep-run-{idx:02d}"
            (runs_dir / f"{ts}_code_review_{idx:02d}.json").write_text(
                json.dumps(payload), encoding="utf-8"
            )

        test_logger = RunLogger(runs_dir=runs_dir)
        load_calls = 0
        real_load = test_logger.load_run

        def _counting_load(path):
            nonlocal load_calls
            load_calls += 1
            return real_load(path)

        monkeypatch.setattr(test_logger, "load_run", _counting_load)
        monkeypatch.setattr(settings_routes, "run_logger", test_logger)

        assert (
            client.post(
                "/api/settings/model-packs",
                json={
                    "id": "dep-pack",
                    "name": "Dep pack",
                    "source": "explicit",
                    "tier_chains": {"2": ["ollama:qwen3:8b"]},
                },
            ).status_code
            == 201
        )

        # Warmup call parses the 15 run files once.
        first = client.get("/api/settings/model-packs/dep-pack/dependencies?version=1")
        assert first.status_code == 200
        expected_ids = [
            *[f"dep-run-{idx:02d}" for idx in range(5, 14)],
            "20260501T001400Z_code_review_14",
        ]
        assert first.json()["recent_run_ids"] == expected_ids
        assert load_calls == 15

        # Subsequent calls hit _METADATA_CACHE and invoke load_run zero times.
        load_calls = 0
        for _ in range(3):
            warm = client.get(
                "/api/settings/model-packs/dep-pack/dependencies?version=1"
            )
            assert warm.status_code == 200
            assert warm.json()["recent_run_ids"] == expected_ids
        assert load_calls == 0

    async def test_heartbeat_probe_stays_responsive_during_pack_dependencies_and_archive(
        self, monkeypatch, tmp_path
    ):
        import asyncio
        import time

        from agentic_v2.server.routes import settings_routes
        from agentic_v2.workflows import run_logger as rl_mod
        from agentic_v2.workflows.run_logger import RunLogger
        from tests._server_test_helpers import make_configured_app

        rl_mod.clear_metadata_cache()
        runs_dir = tmp_path / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        padding = "x" * 60_000
        for idx in range(50):
            ts = f"20260501T00{idx:02d}00Z"
            payload = {
                "run_id": f"hb-run-{idx:02d}",
                "workflow_name": "code_review",
                "status": "success",
                "extra": {
                    "routing": {"pack": {"id": "hb-pack", "version": 1}},
                    "padding": padding,
                },
                "steps": [],
            }
            (runs_dir / f"{ts}_code_review_{idx:02d}.json").write_text(
                json.dumps(payload), encoding="utf-8"
            )

        monkeypatch.setattr(settings_routes, "run_logger", RunLogger(runs_dir=runs_dir))

        app = make_configured_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as async_client:
            created = await async_client.post(
                "/api/settings/model-packs",
                json={
                    "id": "hb-pack",
                    "name": "Heartbeat pack",
                    "source": "explicit",
                    "tier_chains": {"2": ["ollama:qwen3:8b"]},
                },
            )
            assert created.status_code == 201

            stop = asyncio.Event()
            max_gap_ms = 0.0

            async def _heartbeat() -> None:
                nonlocal max_gap_ms
                interval = 0.002
                prev = time.perf_counter()
                while not stop.is_set():
                    await asyncio.sleep(interval)
                    now = time.perf_counter()
                    gap_ms = (now - prev) * 1000.0
                    if gap_ms > max_gap_ms:
                        max_gap_ms = gap_ms
                    prev = now

            hb_task = asyncio.create_task(_heartbeat())
            try:
                # Cold + warm dependency checks and archive must not block the loop.
                cold_resp = await async_client.get(
                    "/api/settings/model-packs/hb-pack/dependencies?version=1"
                )
                assert cold_resp.status_code == 200
                assert len(cold_resp.json()["recent_run_ids"]) == 10

                warm_resp = await async_client.get(
                    "/api/settings/model-packs/hb-pack/dependencies?version=1"
                )
                assert warm_resp.status_code == 200
                assert (
                    warm_resp.json()["recent_run_ids"]
                    == cold_resp.json()["recent_run_ids"]
                )

                archive_resp = await async_client.post(
                    "/api/settings/model-packs/hb-pack/archive?version=1"
                )
                assert archive_resp.status_code == 200
                assert archive_resp.json()["archived"] is True
            finally:
                stop.set()
                await hb_task

            # Generous upper bound for CI jitter, well below a synchronous 50-file stall.
            assert (
                max_gap_ms < 50.0
            ), f"Event loop stalled: max heartbeat gap {max_gap_ms:.2f} ms"

    async def test_simultaneous_settings_changes_are_all_kept(self, monkeypatch):
        """Two changes sent together must not overwrite each other."""
        import asyncio

        from agentic_v2.server.routes import settings_routes
        from tests._server_test_helpers import make_configured_app

        monkeypatch.setattr(settings_routes, "_settings_write_lock", asyncio.Lock())
        transport = httpx.ASGITransport(app=make_configured_app())
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as async_client:
            responses = await asyncio.gather(
                async_client.put(
                    "/api/settings/providers",
                    json={"providers": [{"id": "p1", "type": "ollama"}]},
                ),
                async_client.put(
                    "/api/settings/tiers",
                    json={"tier_overrides": {"2": ["ollama:qwen3:8b"]}},
                ),
                *(
                    async_client.post(
                        "/api/settings/model-packs",
                        json={
                            "id": f"pack-{i}",
                            "name": f"Pack {i}",
                            "source": "explicit",
                            "tier_chains": {"2": ["ollama:qwen3:8b"]},
                        },
                    )
                    for i in range(4)
                ),
            )
        assert all(r.is_success for r in responses)

        saved = settings_routes.load_ui_settings()
        assert [p.id for p in saved.providers] == ["p1"]
        assert saved.tier_overrides
        assert {pack.id for pack in saved.model_packs} >= {
            f"pack-{i}" for i in range(4)
        }
