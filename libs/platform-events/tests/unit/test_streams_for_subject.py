"""Streams.for_subject — the canonical subject->stream resolver.

Origin: 2026-07-05. nats-py's own subject->stream auto-discovery returns
NotFound for a LITERAL subject (``gov.kill_switch.engaged``) covered by a
WILDCARD stream (``gov.>``), which silently dropped the live-exec kill-switch
push subscription. ``Streams.for_subject`` is the single source of truth
callers pass to ``bus.subscribe(stream=...)``; it is derived from the stream
definitions so it can never drift from them.
"""

from __future__ import annotations

import pytest

from platform_events.streams import StreamConfig, Streams


@pytest.mark.unit
class TestStreamsForSubject:
    def test_literal_subject_under_wildcard_stream_resolves(self) -> None:
        # The exact bug: a concrete subject, not a wildcard filter.
        assert Streams.for_subject("gov.kill_switch.engaged") == "GOVERNANCE"
        assert Streams.for_subject("gov.kill_switch.released") == "GOVERNANCE"

    def test_wildcard_filter_resolves(self) -> None:
        assert Streams.for_subject("signals.live.intent.approved.btc") == "SIGNALS"
        assert Streams.for_subject("orders.live.terminal.ADA-USDT") == "ORDERS"
        assert Streams.for_subject("market.candles.BTC") == "MARKET"

    def test_mid_wildcard_audit_subjects_resolve(self) -> None:
        # audit-svc subscribes with '*' in the middle — must still map on prefix.
        assert Streams.for_subject("signals.*.intent.approved.*") == "SIGNALS"
        assert Streams.for_subject("orders.*.filled.*") == "ORDERS"

    def test_exact_root_matches(self) -> None:
        # A subject equal to the stream root (no trailing token) still resolves.
        assert Streams.for_subject("gov") == "GOVERNANCE"

    def test_unknown_prefix_returns_none(self) -> None:
        assert Streams.for_subject("dlq.something") is None
        assert Streams.for_subject("totally.unknown") is None

    def test_prefix_is_not_matched_as_substring(self) -> None:
        # 'governance.x' must NOT match the 'gov' root — boundary is a dot.
        assert Streams.for_subject("governance.foo") is None

    def test_every_declared_stream_is_resolvable(self) -> None:
        # Each stream's own declared subjects must resolve back to that stream.
        for stream in Streams.all():
            for pattern in stream.subjects:
                probe = pattern.replace(".>", ".probe").replace(".*", ".probe")
                assert Streams.for_subject(probe) == stream.name

    def test_all_returns_only_streamconfigs(self) -> None:
        # DLQ is provisioned by nats_client at connect time, not a Streams member.
        streams = Streams.all()
        assert all(isinstance(s, StreamConfig) for s in streams)
        assert {s.name for s in streams} == {
            "MARKET",
            "FEATURES",
            "SIGNALS",
            "ORDERS",
            "PORTFOLIO",
            "EVALUATION",
            "GOVERNANCE",
            "RESEARCH",
            "SYSTEM",
            "AUDIT",
        }
