"""Unit tests for ``scripts/setup_nats.py`` configuration sanity.

These tests do NOT touch a live NATS server. They reason about the
``STREAMS`` constant in setup_nats.py to catch the regression class
that caused the first supervised testnet run's
``RECONCILIATION: insufficient storage resources available`` error:
the cumulative ``max_bytes`` of all streams must fit comfortably
inside ``infrastructure/nats/nats-server.conf``'s ``max_file`` budget,
with headroom for transient over-allocation while existing streams
shrink.

If a future change pushes the sum past the budget, this test fails
at ``make test-unit`` — months before someone tries to start the
local stack and discovers nothing reconciles.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SETUP_NATS = _REPO_ROOT / "scripts" / "setup_nats.py"
_NATS_CONF = _REPO_ROOT / "infrastructure" / "nats" / "nats-server.conf"


def _load_streams() -> list[dict]:
    """Import ``setup_nats.py`` as a module and return its STREAMS list."""
    # The script defines its own NATS connection logic that we don't want
    # to execute on import. importlib lets us load just the module body
    # without invoking ``main()``.
    spec = importlib.util.spec_from_file_location("setup_nats_module", _SETUP_NATS)
    assert spec and spec.loader, "could not load setup_nats.py spec"
    module = importlib.util.module_from_spec(spec)
    sys.modules["setup_nats_module"] = module
    spec.loader.exec_module(module)
    return module.STREAMS


def _read_max_file_gb() -> float:
    """Parse ``max_file`` (e.g. ``50G``) from nats-server.conf."""
    text = _NATS_CONF.read_text()
    m = re.search(r"max_file:\s*(\d+)\s*([GMK]?)", text)
    assert m, f"max_file directive not found in {_NATS_CONF}"
    n = int(m.group(1))
    unit = m.group(2)
    multiplier = {"G": 1, "M": 1 / 1024, "K": 1 / (1024 * 1024), "": 1 / (1024**3)}[unit]
    return n * multiplier


@pytest.mark.unit
def test_total_max_bytes_fits_under_max_file_with_headroom() -> None:
    """Sum of per-stream max_bytes must fit inside JetStream's max_file.

    We require at least 20% headroom for the transient over-allocation
    that occurs while ``setup_nats.py`` shrinks an existing stream
    (the OLD config still occupies disk until the UPDATE is acked).
    """
    streams = _load_streams()
    total_bytes = sum(s["max_bytes"] for s in streams)
    total_gb = total_bytes / (1024**3)
    max_file_gb = _read_max_file_gb()

    headroom_pct = (max_file_gb - total_gb) / max_file_gb * 100
    assert headroom_pct >= 20.0, (
        f"Streams sum to {total_gb:.1f}G of {max_file_gb:.1f}G max_file "
        f"({headroom_pct:.1f}% headroom). Below 20% headroom puts updates at "
        "risk of 'insufficient storage resources available' during transient "
        "over-allocation. Either trim a stream's max_bytes in setup_nats.py "
        "or raise max_file in infrastructure/nats/nats-server.conf."
    )


@pytest.mark.unit
def test_each_stream_has_positive_max_bytes() -> None:
    """No accidental ``-1`` (unlimited) sneaking into local-dev sizes.

    Unlimited would happily consume the entire JetStream budget,
    starving every other stream.
    """
    for stream in _load_streams():
        assert stream["max_bytes"] > 0, f"Stream {stream['name']} has non-positive max_bytes: {stream['max_bytes']}"


@pytest.mark.unit
def test_each_stream_has_positive_max_age() -> None:
    """Retention must be bounded; ``LIMITS`` retention with no age cap
    behaves like unlimited.
    """
    for stream in _load_streams():
        assert stream["max_age"] > 0, f"Stream {stream['name']} has non-positive max_age: {stream['max_age']}"


@pytest.mark.unit
def test_no_duplicate_stream_names() -> None:
    """Defensive: two entries with the same name silently overwrite."""
    streams = _load_streams()
    names = [s["name"] for s in streams]
    assert len(names) == len(set(names)), f"Duplicate stream names: {[n for n in set(names) if names.count(n) > 1]}"


@pytest.mark.unit
def test_provisioned_streams_match_the_canonical_declaration() -> None:
    """setup_nats.py must create exactly the streams platform_events declares.

    Services bind subscriptions with ``Streams.for_subject`` and publish on
    ``Subjects``; a stream provisioned with other subjects (``governance.>``
    where publishers use ``gov.``) makes every publish fail with "no response
    from stream" and the kill-switch push never arrives.
    """
    from platform_events.streams import Streams

    provisioned = {s["name"]: sorted(s["subjects"]) for s in _load_streams()}
    declared = {s.name: sorted(s.subjects) for s in Streams.all()}
    assert provisioned == declared


@pytest.mark.unit
def test_published_subjects_have_a_stream() -> None:
    """Every subject pattern the platform publishes on is owned by a stream."""
    from platform_events.streams import Streams
    from platform_events.subjects import Subjects

    patterns = [v.pattern for v in vars(Subjects).values() if hasattr(v, "pattern")]
    concrete = [re.sub(r"\{\w+\}", "x", p) for p in patterns] + ["risk.audit", "audit.admin.x"]
    orphans = [s for s in concrete if Streams.for_subject(s) is None]
    assert orphans == []
