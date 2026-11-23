"""Unit tests for :mod:`platform_config.nats_client`.

These tests cover the wrapper-layer behaviour of :class:`NatsBus`:
how it builds the underlying ``nats.connect()`` call, how its
disconnect / reconnect / close / error callbacks log, and that it
carries the URL it was connected with for diagnostics. The actual
NATS-server interaction is deliberately mocked out — that path is
exercised end-to-end by the failure-injection drills (Scenario A in
particular) and by the integration suite.

Why these tests matter
----------------------
The failure-injection drill ``scripts/drill_nats_outage.py`` revealed
that with the nats-py defaults (``max_reconnect_attempts=60``,
``reconnect_time_wait=2``), a NATS outage longer than ~120 seconds
permanently transitions the client to ``CLOSED`` and the dispatcher
sees ``nats: connection closed`` forever after. Production must
survive arbitrary-length outages (k8s rolling restart, NATS server
upgrade, network partition), so the wrapper now passes
``max_reconnect_attempts=-1`` (infinite) and explicit observability
callbacks. A regression here would silently break that.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from platform_config.nats_client import NatsBus


@pytest.mark.unit
class TestNatsBusConnect:
    """``NatsBus.connect`` must request infinite reconnects + lifecycle hooks."""

    @pytest.fixture
    def fake_nc(self) -> MagicMock:
        """Stand-in for the underlying ``nats.aio.client.Client`` instance."""
        nc = MagicMock()
        # ``jetstream()`` is sync in nats-py and returns a context object.
        nc.jetstream.return_value = MagicMock(name="JetStreamContext")
        nc.is_closed = False
        return nc

    @pytest.mark.asyncio
    async def test_passes_infinite_reconnect_attempts(self, fake_nc: MagicMock) -> None:
        """``max_reconnect_attempts=-1`` is the difference between "survive
        a long outage" and "permanently dead after 120 seconds"."""
        bus = NatsBus()
        with patch(
            "platform_config.nats_client.nats.connect",
            new=AsyncMock(return_value=fake_nc),
        ) as m_connect:
            await bus.connect("nats://example:4222")

        assert m_connect.await_count == 1
        kwargs = m_connect.call_args.kwargs
        assert kwargs["max_reconnect_attempts"] == -1, (
            "must request infinite reconnects so a >120s NATS outage doesn't permanently close the connection"
        )

    @pytest.mark.asyncio
    async def test_registers_lifecycle_callbacks(self, fake_nc: MagicMock) -> None:
        """Disconnect/reconnect/closed/error callbacks must be wired so
        operators see the connection lifecycle in the structured log."""
        bus = NatsBus()
        with patch(
            "platform_config.nats_client.nats.connect",
            new=AsyncMock(return_value=fake_nc),
        ) as m_connect:
            await bus.connect("nats://example:4222")

        kwargs = m_connect.call_args.kwargs
        for cb_name in (
            "disconnected_cb",
            "reconnected_cb",
            "closed_cb",
            "error_cb",
        ):
            assert callable(kwargs.get(cb_name)), f"connect() must register {cb_name} (got {kwargs.get(cb_name)!r})"

    @pytest.mark.asyncio
    async def test_remembers_url_for_diagnostics(self, fake_nc: MagicMock) -> None:
        """The URL must survive on the bus so callbacks (and tests) can
        report which server we were talking to."""
        bus = NatsBus()
        with patch(
            "platform_config.nats_client.nats.connect",
            new=AsyncMock(return_value=fake_nc),
        ):
            await bus.connect("nats://example:4222")

        # Internal attribute — verified to keep the contract stable for
        # the callbacks below.
        assert bus._url == "nats://example:4222"  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_reconnected_callback_logs(self, fake_nc: MagicMock) -> None:
        """The reconnected callback must emit a structured log entry. This
        is the single positive signal that recovery actually happened —
        without it, an operator can't distinguish "still healing" from
        "back to healthy".

        We patch the module-level structlog logger directly. ``caplog``
        does not capture structlog output by default, and we don't want
        to hard-couple this test to the project's structlog
        configuration.
        """
        bus = NatsBus()
        with (
            patch(
                "platform_config.nats_client.nats.connect",
                new=AsyncMock(return_value=fake_nc),
            ) as m_connect,
            patch("platform_config.nats_client.logger") as m_logger,
        ):
            await bus.connect("nats://example:4222")
            reconnected_cb = m_connect.call_args.kwargs["reconnected_cb"]
            await reconnected_cb()

        # Find the call that logged the reconnect — there will be one
        # connect-time call and one reconnect-time call. We don't pin
        # the exact event name beyond requiring "reconnect" in it so a
        # rename to e.g. ``nats_reconnect_succeeded`` doesn't break us.
        events = [c.args[0] for c in m_logger.info.call_args_list]
        assert any("reconnect" in e.lower() for e in events), (
            f"expected a reconnect log line; got info events: {events}"
        )

    @pytest.mark.asyncio
    async def test_disconnected_callback_logs(self, fake_nc: MagicMock) -> None:
        """The disconnect callback emits a log entry distinct from the
        permanent-close path. Operators need to tell "transient blip"
        from "we gave up"."""
        bus = NatsBus()
        with (
            patch(
                "platform_config.nats_client.nats.connect",
                new=AsyncMock(return_value=fake_nc),
            ) as m_connect,
            patch("platform_config.nats_client.logger") as m_logger,
        ):
            await bus.connect("nats://example:4222")
            disconnected_cb = m_connect.call_args.kwargs["disconnected_cb"]
            await disconnected_cb()

        events = [c.args[0] for c in m_logger.warning.call_args_list]
        assert any("disconnect" in e.lower() for e in events), (
            f"expected a disconnect log line; got warning events: {events}"
        )

    @pytest.mark.asyncio
    async def test_error_callback_does_not_raise(self, fake_nc: MagicMock) -> None:
        """The error callback must swallow exceptions — re-raising would
        propagate into the nats-py reconnect loop and could mask the
        underlying transport error with a callback bug."""
        bus = NatsBus()
        with patch(
            "platform_config.nats_client.nats.connect",
            new=AsyncMock(return_value=fake_nc),
        ) as m_connect:
            await bus.connect("nats://example:4222")

        error_cb = m_connect.call_args.kwargs["error_cb"]
        # Should not raise — must handle errors gracefully.
        await error_cb(RuntimeError("simulated transport error"))


@pytest.mark.unit
class TestNatsBusPublish:
    """Publish must surface the underlying connection error rather than
    silently dropping. Drill C/D + Scenario A all rely on this."""

    @pytest.mark.asyncio
    async def test_publish_propagates_connection_error(self) -> None:
        """If JetStream raises, the bus MUST re-raise — the outbox dispatcher
        relies on the exception to bump ``attempt_count`` and ``last_error``.
        Swallowing here would silently lose events."""
        bus = NatsBus()
        # Wire a JetStream stub directly so we don't have to pretend-connect.
        js_stub = MagicMock()
        js_stub.publish = AsyncMock(side_effect=RuntimeError("nats: simulated outage"))
        bus._js = js_stub  # type: ignore[attr-defined]

        with pytest.raises(RuntimeError, match="simulated outage"):
            await bus.publish("signals.live.intent.approved.BTCUSDT", {"k": "v"})
