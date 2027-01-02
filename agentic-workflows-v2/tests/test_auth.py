"""Tests for API key authentication middleware."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import StreamingResponse
from starlette.testclient import TestClient

from agentic_v2.server.auth import (
    APIKeyMiddleware,
    AuthThrottle,
    extract_http_token,
    extract_websocket_token,
    get_allowed_origins,
    is_token_authorized,
    is_websocket_origin_allowed,
    websocket_uses_query_token,
)


@pytest.mark.parametrize(
    ("token", "api_key", "expected"),
    [
        ("test-secret-key", "test-secret-key", True),
        ("wrong", "test-secret-key", False),
        ("café", "test-secret-key", False),
        ("test-secret-key", "café", False),
        ("café", "café", True),
        (None, "test-secret-key", False),
        (None, None, True),
    ],
)
def test_is_token_authorized_handles_non_ascii(
    token: str | None, api_key: str | None, expected: bool
) -> None:
    """``secrets.compare_digest`` raises on non-ASCII ``str``; the check must not."""
    assert is_token_authorized(token, api_key) is expected


def _make_app(api_key: str | None) -> FastAPI:
    """Create a minimal FastAPI app with auth middleware for testing."""
    app = FastAPI()
    app.add_middleware(APIKeyMiddleware)

    @app.get("/api/run")
    async def protected_route():
        return {"data": "secret"}

    @app.get("/api/health")
    async def health_route():
        return {"status": "ok"}

    @app.get("/api/runs/{run_id}/stream")
    async def stream_route(run_id: str):
        async def event_stream():
            yield f"data: {run_id}\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.get("/docs")
    async def docs_route():
        return {"docs": True}

    @app.get("/openapi.json")
    async def openapi_route():
        return {"openapi": "3.0"}

    @app.get("/static/app.js")
    async def static_route():
        return {"js": True}

    return app


class TestExtractToken:
    """Unit tests for extract_http_token helper."""

    def _make_request(self, headers: dict[str, str]) -> Request:
        """Create a minimal ASGI scope for testing."""
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/run",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        }
        return Request(scope)

    def test_bearer_token_extracted(self) -> None:
        """Authorization: Bearer <key> returns the key."""
        request = self._make_request({"authorization": "Bearer test-key-123"})
        token = extract_http_token(request)
        assert token is not None
        assert token.value == "test-key-123"
        assert token.source == "authorization"

    def test_bearer_case_insensitive(self) -> None:
        """'bearer' prefix is case-insensitive."""
        request = self._make_request({"authorization": "BEARER my-key"})
        token = extract_http_token(request)
        assert token is not None
        assert token.value == "my-key"
        assert token.source == "authorization"

    def test_x_api_key_header_extracted(self) -> None:
        """X-API-Key header is extracted."""
        request = self._make_request({"x-api-key": "xkey-456"})
        token = extract_http_token(request)
        assert token is not None
        assert token.value == "xkey-456"
        assert token.source == "x-api-key"

    def test_bearer_takes_precedence_over_x_api_key(self) -> None:
        """Bearer token is checked before X-API-Key."""
        request = self._make_request(
            {
                "authorization": "Bearer bearer-key",
                "x-api-key": "x-key",
            }
        )
        token = extract_http_token(request)
        assert token is not None
        assert token.value == "bearer-key"
        assert token.source == "authorization"

    def test_no_token_returns_none(self) -> None:
        """Missing headers returns None."""
        request = self._make_request({})
        assert extract_http_token(request) is None

    def test_bearer_with_extra_whitespace(self) -> None:
        """Bearer token with surrounding whitespace is stripped."""
        request = self._make_request({"authorization": "Bearer   padded-key  "})
        token = extract_http_token(request)
        assert token is not None
        assert token.value == "padded-key"
        assert token.source == "authorization"

    def test_non_bearer_auth_returns_none(self) -> None:
        """Non-Bearer Authorization (e.g. Basic) returns None."""
        request = self._make_request({"authorization": "Basic dXNlcjpwYXNz"})
        assert extract_http_token(request) is None


class TestWebSocketAuthHelpers:
    """Unit tests for shared WebSocket auth helpers."""

    def _make_websocket(
        self,
        *,
        headers: dict[str, str] | None = None,
        query_string: bytes = b"",
        host: str = "testserver",
    ) -> WebSocket:
        scope = {
            "type": "websocket",
            "scheme": "ws",
            "path": "/ws/execution/run-1",
            "headers": [
                (b"host", host.encode()),
                *[(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
            ],
            "query_string": query_string,
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
            "subprotocols": [],
        }

        async def receive():
            return {"type": "websocket.disconnect"}

        async def send(message):
            return None

        return WebSocket(scope, receive=receive, send=send)

    def test_extract_websocket_token_prefers_authorization_header(self) -> None:
        websocket = self._make_websocket(
            headers={
                "authorization": "Bearer primary-token",
                "x-api-key": "secondary-token",
            },
            query_string=b"token=query-token",
        )

        token = extract_websocket_token(websocket)

        assert token is not None
        assert token.value == "primary-token"
        assert token.source == "authorization"

    def test_extract_websocket_token_does_not_use_query_parameter(self) -> None:
        websocket = self._make_websocket(query_string=b"token=query-token")

        token = extract_websocket_token(websocket)

        assert token is None
        assert websocket_uses_query_token(websocket) is True

    def test_same_host_websocket_origin_is_allowed(self) -> None:
        websocket = self._make_websocket(headers={"origin": "http://testserver"})
        assert is_websocket_origin_allowed(websocket) is True

    def test_disallowed_websocket_origin_is_rejected(self) -> None:
        websocket = self._make_websocket(
            headers={"origin": "https://evil.example"},
            host="api.example",
        )
        assert (
            is_websocket_origin_allowed(websocket, ["https://allowed.example"]) is False
        )

    def test_get_allowed_origins_uses_default_when_env_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("AGENTIC_CORS_ORIGINS", raising=False)
        origins = get_allowed_origins()
        assert "http://localhost:5173" in origins

    def test_get_allowed_origins_drops_an_entry_that_is_only_a_slash(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AGENTIC_CORS_ORIGINS", "https://a.example/, /")
        assert get_allowed_origins() == ["https://a.example"]


class TestAPIKeyMiddlewareNoKey:
    """Tests when AGENTIC_API_KEY is not set (auth disabled)."""

    def test_no_api_key_env_allows_all_requests(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When AGENTIC_API_KEY is unset, all requests pass through."""
        monkeypatch.delenv("AGENTIC_API_KEY", raising=False)
        app = _make_app(api_key=None)
        client = TestClient(app)

        response = client.get("/api/run")
        assert response.status_code == 200
        assert response.json() == {"data": "secret"}


class TestAPIKeyMiddlewareWithKey:
    """Tests when AGENTIC_API_KEY is set (auth enabled)."""

    @pytest.fixture(autouse=True)
    def _set_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Configure a test API key for all tests in this class."""
        monkeypatch.setenv("AGENTIC_API_KEY", "test-secret-key")

    def test_valid_bearer_token_passes(self) -> None:
        """Valid Bearer token returns 200 for /api/run."""
        app = _make_app(api_key="test-secret-key")
        client = TestClient(app)

        response = client.get(
            "/api/run",
            headers={"Authorization": "Bearer test-secret-key"},
        )
        assert response.status_code == 200
        assert response.json() == {"data": "secret"}

    def test_valid_x_api_key_header_passes(self) -> None:
        """Valid X-API-Key header returns 200."""
        app = _make_app(api_key="test-secret-key")
        client = TestClient(app)

        response = client.get(
            "/api/run",
            headers={"X-API-Key": "test-secret-key"},
        )
        assert response.status_code == 200

    def test_invalid_token_returns_401(self) -> None:
        """Wrong token returns 401 with expected error body."""
        app = _make_app(api_key="test-secret-key")
        client = TestClient(app)

        response = client.get(
            "/api/run",
            headers={"Authorization": "Bearer wrong-key"},
        )
        assert response.status_code == 401
        assert "Invalid or missing API key" in response.json()["detail"]

    @pytest.mark.parametrize(
        "headers",
        [
            {"X-API-Key": b"caf\xe9"},
            {"Authorization": b"Bearer caf\xe9"},
        ],
    )
    def test_non_ascii_token_returns_401(self, headers: dict[str, bytes]) -> None:
        """A non-ASCII key is a wrong key (401), not a server error."""
        app = _make_app(api_key="test-secret-key")
        # Own throttle: these failures must not count against the
        # process-level one the other tests in this module share.
        app.state.auth_throttle = AuthThrottle()
        client = TestClient(app, raise_server_exceptions=False)

        response = client.get("/api/run", headers=headers)

        assert response.status_code == 401
        assert "Invalid or missing API key" in response.json()["detail"]

    def test_missing_token_returns_401(self) -> None:
        """No auth header on protected route returns 401."""
        app = _make_app(api_key="test-secret-key")
        client = TestClient(app)

        response = client.get("/api/run")
        assert response.status_code == 401

    def test_health_endpoint_bypasses_auth(self) -> None:
        """GET /api/health does not require authentication."""
        app = _make_app(api_key="test-secret-key")
        client = TestClient(app)

        response = client.get("/api/health")
        assert response.status_code == 200

    def test_docs_endpoint_bypasses_auth(self) -> None:
        """GET /docs bypasses auth check."""
        app = _make_app(api_key="test-secret-key")
        client = TestClient(app)

        response = client.get("/docs")
        assert response.status_code == 200

    def test_non_api_routes_bypass_auth(self) -> None:
        """Non-/api/ paths (static files) are not gated."""
        app = _make_app(api_key="test-secret-key")
        client = TestClient(app)

        response = client.get("/static/app.js")
        assert response.status_code == 200

    def test_whitespace_stripped_from_x_api_key(self) -> None:
        """X-API-Key header with surrounding whitespace is stripped."""
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/run",
            "headers": [(b"x-api-key", b"  spaced  ")],
        }
        request = Request(scope)
        token = extract_http_token(request)
        assert token is not None
        assert token.value == "spaced"
        assert token.source == "x-api-key"

    def test_sse_route_requires_auth(self) -> None:
        """SSE endpoints remain protected by the shared HTTP auth policy."""
        app = _make_app(api_key="test-secret-key")
        client = TestClient(app)

        response = client.get("/api/runs/run-1/stream")

        assert response.status_code == 401

    def test_sse_route_accepts_bearer_auth(self) -> None:
        """Authenticated SSE requests pass through middleware."""
        app = _make_app(api_key="test-secret-key")
        client = TestClient(app)

        response = client.get(
            "/api/runs/run-1/stream",
            headers={"Authorization": "Bearer test-secret-key"},
        )

        assert response.status_code == 200

    def test_sse_route_accepts_x_api_key_auth(self) -> None:
        """SSE endpoints accept the shared X-API-Key transport."""
        app = _make_app(api_key="test-secret-key")
        client = TestClient(app)

        response = client.get(
            "/api/runs/run-1/stream",
            headers={"X-API-Key": "test-secret-key"},
        )

        assert response.status_code == 200
