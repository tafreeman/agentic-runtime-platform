"""Tests for MCP connection manager.

Validates:
- Connection lifecycle (connect, disconnect, reconnect)
- Exponential backoff with jitter
- Connection deduplication by signature
- Auth failure suppression (15-minute cooldown)
- Concurrent connection safety
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentic_v2.integrations.mcp.protocol.client import McpProtocolClient
from agentic_v2.integrations.mcp.runtime.backoff import ExponentialBackoff
from agentic_v2.integrations.mcp.runtime.manager import (
    McpConnectionManager,
    _compute_server_signature,
)
from agentic_v2.integrations.mcp.types import (
    McpServerConfig,
    McpStdioConfig,
    TransportType,
)


class TestServerSignature:
    """Test server signature computation for deduplication."""

    def test_signature_same_for_identical_configs(self):
        """Test identical configs produce same signature."""
        config1 = McpServerConfig(
            name="server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd", args=["arg1"]),
        )
        config2 = McpServerConfig(
            name="server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd", args=["arg1"]),
        )

        sig1 = _compute_server_signature(config1)
        sig2 = _compute_server_signature(config2)

        assert sig1 == sig2

    def test_signature_different_for_different_commands(self):
        """Test different commands produce different signatures."""
        config1 = McpServerConfig(
            name="server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd1"),
        )
        config2 = McpServerConfig(
            name="server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd2"),
        )

        sig1 = _compute_server_signature(config1)
        sig2 = _compute_server_signature(config2)

        assert sig1 != sig2

    def test_signature_different_for_different_args(self):
        """Test different args produce different signatures."""
        config1 = McpServerConfig(
            name="server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd", args=["arg1"]),
        )
        config2 = McpServerConfig(
            name="server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd", args=["arg2"]),
        )

        sig1 = _compute_server_signature(config1)
        sig2 = _compute_server_signature(config2)

        assert sig1 != sig2


@pytest.mark.asyncio
class TestMcpConnectionManager:
    """Test McpConnectionManager connection lifecycle."""

    def test_manager_creation(self):
        """Test creating connection manager."""
        manager = McpConnectionManager()
        assert manager is not None
        assert len(manager._connections) == 0

    async def test_connect_success(self, sample_stdio_config):
        """Test successful connection to MCP server."""
        manager = McpConnectionManager()

        with patch(
            "agentic_v2.integrations.mcp.runtime.manager.StdioTransport"
        ) as MockTransport:
            mock_transport = MagicMock()
            mock_transport.start = AsyncMock()
            MockTransport.return_value = mock_transport

            with patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient"
            ) as MockClient:
                mock_client = MagicMock(spec=McpProtocolClient)
                mock_client.initialize = AsyncMock(
                    return_value={
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "serverInfo": {"name": "test", "version": "1.0"},
                    }
                )
                mock_client.close = AsyncMock()
                MockClient.return_value = mock_client

                client = await manager.connect(sample_stdio_config)

                assert client is not None
                assert sample_stdio_config.name in manager._connections
                mock_client.initialize.assert_called_once()

    async def test_connect_deduplication(self, sample_stdio_config):
        """Test connecting to same server twice returns same client."""
        manager = McpConnectionManager()

        with patch(
            "agentic_v2.integrations.mcp.runtime.manager.StdioTransport"
        ) as MockTransport:
            mock_transport = MagicMock()
            mock_transport.start = AsyncMock()
            MockTransport.return_value = mock_transport

            with patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient"
            ) as MockClient:
                mock_client = MagicMock()
                mock_client.connect = AsyncMock()
                mock_client.initialize = AsyncMock(
                    return_value={
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "serverInfo": {"name": "test", "version": "1.0"},
                    }
                )
                mock_client.close = AsyncMock()
                MockClient.return_value = mock_client

                client1 = await manager.connect(sample_stdio_config)
                client2 = await manager.connect(sample_stdio_config)

                # Should return same client
                assert client1 is client2
                # Initialize should only be called once
                assert mock_client.initialize.call_count == 1

    async def test_disconnect(self, sample_stdio_config):
        """Test disconnecting from server."""
        manager = McpConnectionManager()

        with patch("agentic_v2.integrations.mcp.runtime.manager.StdioTransport"):
            with patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient"
            ) as MockClient:
                mock_client = MagicMock()
                mock_client.connect = AsyncMock()
                mock_client.initialize = AsyncMock(
                    return_value={
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "serverInfo": {"name": "test", "version": "1.0"},
                    }
                )
                mock_client.close = AsyncMock()
                MockClient.return_value = mock_client

                await manager.connect(sample_stdio_config)
                await manager.disconnect(sample_stdio_config.name)

                # Connection should be removed
                assert sample_stdio_config.name not in manager._connections
                mock_client.close.assert_called_once()

    async def test_disconnect_all(self, sample_stdio_config):
        """Test disconnecting all connections at the same time."""
        manager = McpConnectionManager()
        # Lets the clients close only once both have started to, because a
        # slow server must not use up the time that the others need.
        both_closing = asyncio.Barrier(2)

        # Create two different configs
        config2 = McpServerConfig(
            name="server2",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd2"),
        )

        with patch("agentic_v2.integrations.mcp.runtime.manager.StdioTransport"):
            with patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient"
            ) as MockClient:
                mock_clients = []
                for _ in range(2):
                    mock_client = MagicMock()
                    mock_client.connect = AsyncMock()
                    mock_client.initialize = AsyncMock(
                        return_value={
                            "protocolVersion": "2024-11-05",
                            "capabilities": {},
                            "serverInfo": {"name": "test", "version": "1.0"},
                        }
                    )
                    mock_client.close = AsyncMock(side_effect=both_closing.wait)
                    mock_clients.append(mock_client)

                MockClient.side_effect = mock_clients

                await manager.connect(sample_stdio_config)
                await manager.connect(config2)

                async with asyncio.timeout(5):
                    await manager.disconnect_all()

                # All connections should be removed
                assert len(manager._connections) == 0
                # All clients should be closed
                for mock_client in mock_clients:
                    mock_client.close.assert_called_once()

    async def test_reconnect_after_disconnect(self, sample_stdio_config):
        """Test reconnecting after disconnect creates new connection."""
        manager = McpConnectionManager()

        with patch(
            "agentic_v2.integrations.mcp.runtime.manager.StdioTransport"
        ) as MockTransport:
            mock_transport = MagicMock()
            mock_transport.start = AsyncMock()
            MockTransport.return_value = mock_transport

            with patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient"
            ) as MockClient:
                mock_clients = []
                for _ in range(2):
                    mock_client = MagicMock()
                    mock_client.connect = AsyncMock()
                    mock_client.initialize = AsyncMock(
                        return_value={
                            "protocolVersion": "2024-11-05",
                            "capabilities": {},
                            "serverInfo": {"name": "test", "version": "1.0"},
                        }
                    )
                    mock_client.close = AsyncMock()
                    mock_clients.append(mock_client)

                MockClient.side_effect = mock_clients

                client1 = await manager.connect(sample_stdio_config)
                await manager.disconnect(sample_stdio_config.name)
                client2 = await manager.connect(sample_stdio_config)

                # Should be different clients
                assert client1 is not client2

    async def test_connect_healthy_server_not_blocked_by_slow_connect(self):
        """Connecting to healthy server B returns immediately while server A blocks in _attempt_connect."""
        manager = McpConnectionManager()
        config_a = McpServerConfig(
            name="slow-server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd-a"),
        )
        config_b = McpServerConfig(
            name="healthy-server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd-b"),
        )

        server_a_started = asyncio.Event()
        release_server_a = asyncio.Event()

        async def slow_connect() -> None:
            server_a_started.set()
            await release_server_a.wait()

        client_a = MagicMock()
        client_a.is_initialized = True
        client_a.connect = AsyncMock(side_effect=slow_connect)
        client_a.initialize = AsyncMock(
            return_value={
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "serverInfo": {"name": "a", "version": "1.0"},
            }
        )
        client_a.close = AsyncMock()

        client_b = MagicMock()
        client_b.is_initialized = True
        client_b.connect = AsyncMock()
        client_b.initialize = AsyncMock(
            return_value={
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "serverInfo": {"name": "b", "version": "1.0"},
            }
        )
        client_b.close = AsyncMock()

        with (
            patch("agentic_v2.integrations.mcp.runtime.manager.StdioTransport"),
            patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient",
                side_effect=[client_a, client_b],
            ),
        ):
            task_a = asyncio.create_task(manager.connect(config_a))
            await asyncio.wait_for(server_a_started.wait(), timeout=2)

            async with asyncio.timeout(2):
                result_b = await manager.connect(config_b)

            assert result_b is client_b
            assert not task_a.done()
            assert manager.get_connection("healthy-server") is client_b
            assert "healthy-server" in manager.list_connections()

            release_server_a.set()
            result_a = await asyncio.wait_for(task_a, timeout=2)
            assert result_a is client_a

    async def test_connect_healthy_server_not_blocked_by_retry_backoff(self):
        """Connecting to healthy server B returns immediately while server A sleeps in _schedule_retry."""
        manager = McpConnectionManager()
        config_a = McpServerConfig(
            name="retrying-server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd-a"),
        )
        config_b = McpServerConfig(
            name="healthy-server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd-b"),
        )

        retry_sleep_started = asyncio.Event()
        release_retry_sleep = asyncio.Event()

        async def blocking_sleep(_delay: float) -> None:
            retry_sleep_started.set()
            await release_retry_sleep.wait()

        failing_client_a = MagicMock()
        failing_client_a.is_initialized = False
        failing_client_a.connect = AsyncMock(side_effect=TimeoutError("timed out"))
        failing_client_a.close = AsyncMock()

        recovered_client_a = MagicMock()
        recovered_client_a.is_initialized = True
        recovered_client_a.connect = AsyncMock()
        recovered_client_a.initialize = AsyncMock(
            return_value={
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "serverInfo": {"name": "a", "version": "1.0"},
            }
        )
        recovered_client_a.close = AsyncMock()

        client_b = MagicMock()
        client_b.is_initialized = True
        client_b.connect = AsyncMock()
        client_b.initialize = AsyncMock(
            return_value={
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "serverInfo": {"name": "b", "version": "1.0"},
            }
        )
        client_b.close = AsyncMock()

        def build_client(transport: MagicMock) -> MagicMock:
            if transport.command == "cmd-b":
                return client_b
            if not failing_client_a.connect.called:
                return failing_client_a
            return recovered_client_a

        def build_transport(command: str, **_kwargs: object) -> MagicMock:
            transport = MagicMock()
            transport.command = command
            return transport

        with (
            patch(
                "agentic_v2.integrations.mcp.runtime.manager.StdioTransport",
                side_effect=build_transport,
            ),
            patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient",
                side_effect=build_client,
            ),
            patch(
                "agentic_v2.integrations.mcp.runtime.manager.asyncio.sleep",
                side_effect=blocking_sleep,
            ),
        ):
            task_a = asyncio.create_task(manager.connect(config_a))
            await asyncio.wait_for(retry_sleep_started.wait(), timeout=2)

            async with asyncio.timeout(2):
                result_b = await manager.connect(config_b)

            assert result_b is client_b
            assert not task_a.done()

            release_retry_sleep.set()
            result_a = await asyncio.wait_for(task_a, timeout=2)
            assert result_a is recovered_client_a

    async def test_concurrent_connect_same_server_deduplicates(
        self, sample_stdio_config
    ):
        """Two concurrent connect() calls for the same server initialize only one client."""
        manager = McpConnectionManager()
        connect_started = asyncio.Event()
        release_connect = asyncio.Event()

        async def gated_connect() -> None:
            connect_started.set()
            await release_connect.wait()

        mock_client = MagicMock(spec=McpProtocolClient)
        mock_client.is_initialized = True
        mock_client.connect = AsyncMock(side_effect=gated_connect)
        mock_client.initialize = AsyncMock(
            return_value={
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "serverInfo": {"name": "test", "version": "1.0"},
            }
        )
        mock_client.close = AsyncMock()

        with (
            patch("agentic_v2.integrations.mcp.runtime.manager.StdioTransport"),
            patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient",
                return_value=mock_client,
            ) as mock_client_cls,
        ):
            task1 = asyncio.create_task(manager.connect(sample_stdio_config))
            await asyncio.wait_for(connect_started.wait(), timeout=2)

            task2 = asyncio.create_task(manager.connect(sample_stdio_config))
            await asyncio.sleep(0)
            assert not task2.done()

            release_connect.set()
            client1, client2 = await asyncio.wait_for(
                asyncio.gather(task1, task2), timeout=2
            )

            assert client1 is mock_client
            assert client2 is mock_client
            assert client1 is client2
            assert mock_client_cls.call_count == 1
            assert mock_client.initialize.call_count == 1

    async def test_slow_disconnect_does_not_block_other_server_connect(self):
        """A slow disconnect(server_a) must not block connect(server_b)."""
        manager = McpConnectionManager()
        config_a = McpServerConfig(
            name="slow-close-server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd-a"),
        )
        config_b = McpServerConfig(
            name="fast-server",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd-b"),
        )

        close_started = asyncio.Event()
        release_close = asyncio.Event()

        async def slow_close() -> None:
            close_started.set()
            await release_close.wait()

        client_a = MagicMock()
        client_a.is_initialized = True
        client_a.connect = AsyncMock()
        client_a.initialize = AsyncMock(
            return_value={
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "serverInfo": {"name": "a", "version": "1.0"},
            }
        )
        client_a.close = AsyncMock(side_effect=slow_close)

        client_b = MagicMock()
        client_b.is_initialized = True
        client_b.connect = AsyncMock()
        client_b.initialize = AsyncMock(
            return_value={
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "serverInfo": {"name": "b", "version": "1.0"},
            }
        )
        client_b.close = AsyncMock()

        with (
            patch("agentic_v2.integrations.mcp.runtime.manager.StdioTransport"),
            patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient",
                side_effect=[client_a, client_b],
            ),
        ):
            await manager.connect(config_a)

            disconnect_task = asyncio.create_task(manager.disconnect(config_a.name))
            await asyncio.wait_for(close_started.wait(), timeout=2)

            async with asyncio.timeout(2):
                result_b = await manager.connect(config_b)

            assert result_b is client_b
            assert not disconnect_task.done()

            release_close.set()
            await asyncio.wait_for(disconnect_task, timeout=2)

            assert config_a.name not in manager._connections
            assert manager.get_connection(config_b.name) is client_b

    async def test_per_server_lock_pruned_after_disconnect_and_disconnect_all(self):
        """Unused per-server locks are pruned after disconnect unless a waiter is queued."""
        manager = McpConnectionManager()
        config_a = McpServerConfig(
            name="transient-a",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd-a"),
        )
        config_b = McpServerConfig(
            name="transient-b",
            transport_type=TransportType.STDIO,
            stdio=McpStdioConfig(command="cmd-b"),
        )

        close_started = asyncio.Event()
        release_close = asyncio.Event()

        async def gated_close() -> None:
            close_started.set()
            await release_close.wait()

        def make_client(close_side_effect: object = None) -> MagicMock:
            client = MagicMock()
            client.is_initialized = True
            client.connect = AsyncMock()
            client.initialize = AsyncMock(
                return_value={
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "serverInfo": {"name": "srv", "version": "1.0"},
                }
            )
            client.close = AsyncMock(side_effect=close_side_effect)
            return client

        clients = [
            make_client(close_side_effect=gated_close),
            make_client(),
            make_client(),
        ]

        with (
            patch("agentic_v2.integrations.mcp.runtime.manager.StdioTransport"),
            patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient",
                side_effect=clients,
            ),
        ):
            await manager.connect(config_a)
            await manager.connect(config_b)
            assert set(manager._server_locks.keys()) == {config_a.name, config_b.name}

            # Start disconnecting server_a while a reconnect for server_a queues on the same lock.
            disconnect_a = asyncio.create_task(manager.disconnect(config_a.name))
            await asyncio.wait_for(close_started.wait(), timeout=2)
            reconnect_a = asyncio.create_task(manager.connect(config_a))
            await asyncio.sleep(0)

            lock_during_wait = manager._server_locks[config_a.name]
            release_close.set()
            await asyncio.wait_for(disconnect_a, timeout=2)
            reconnected_client = await asyncio.wait_for(reconnect_a, timeout=2)

            assert reconnected_client is clients[2]
            assert manager._server_locks[config_a.name] is lock_during_wait

            # Now disconnect with no waiters: lock must be pruned.
            await manager.disconnect(config_a.name)
            assert config_a.name not in manager._server_locks
            assert config_a.name not in manager._server_lock_waiters
            assert config_b.name in manager._server_locks

            # disconnect_all prunes all remaining locks.
            await manager.disconnect_all()
            assert manager._server_locks == {}
            assert manager._server_lock_waiters == {}


class TestBackoffStrategy:
    """Test exponential backoff strategy."""

    def test_backoff_initial_delay(self):
        """Test backoff starts at 1 second."""
        backoff = ExponentialBackoff(max_attempts=5)
        delay = backoff.next_delay()

        # Should be around 1 second (±20% jitter)
        assert 0.8 <= delay <= 1.2

    def test_backoff_exponential_growth(self):
        """Test backoff grows exponentially."""
        backoff = ExponentialBackoff(max_attempts=5)

        delay1 = backoff.next_delay()
        delay2 = backoff.next_delay()
        delay3 = backoff.next_delay()

        # Each delay should be roughly double (accounting for jitter)
        assert delay2 > delay1
        assert delay3 > delay2

    def test_backoff_max_delay(self):
        """Test backoff caps at max delay."""
        backoff = ExponentialBackoff(max_attempts=10, max_delay=30)

        # Exhaust attempts to reach max
        for _ in range(10):
            delay = backoff.next_delay()

        # Should not exceed max delay (with jitter tolerance)
        assert delay <= 36  # 30 * 1.2 (max jitter)

    def test_backoff_max_attempts_exceeded(self):
        """Test backoff returns None after max attempts."""
        backoff = ExponentialBackoff(max_attempts=3)

        backoff.next_delay()  # Attempt 1
        backoff.next_delay()  # Attempt 2
        backoff.next_delay()  # Attempt 3
        result = backoff.next_delay()  # Attempt 4 (exceeded)

        assert result is None

    def test_backoff_reset(self):
        """Test reset() restarts backoff from beginning."""
        backoff = ExponentialBackoff(max_attempts=5)

        backoff.next_delay()
        backoff.next_delay()
        backoff.reset()

        delay = backoff.next_delay()

        # Should be back to initial delay
        assert 0.8 <= delay <= 1.2

    def test_backoff_jitter_variance(self):
        """Test jitter adds variance to delays."""
        backoff1 = ExponentialBackoff(max_attempts=5)
        backoff2 = ExponentialBackoff(max_attempts=5)

        # Get delays from two independent backoff instances
        delays1 = [backoff1.next_delay() for _ in range(3)]
        delays2 = [backoff2.next_delay() for _ in range(3)]

        # Due to jitter, delays should not be identical
        # (very unlikely to match exactly)
        assert delays1 != delays2
