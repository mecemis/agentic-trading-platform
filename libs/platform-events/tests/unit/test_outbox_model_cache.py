"""make_outbox_model is idempotent per table.

Two callers in one process (a service and a test, or two services sharing a
lib) asking for the same outbox table used to raise ``Table ... is already
defined for this MetaData instance``.
"""

from __future__ import annotations

import pytest

from platform_events.outbox import make_outbox_model

pytestmark = pytest.mark.unit


def test_same_table_twice_returns_the_same_model() -> None:
    first = make_outbox_model(schema="example_cache", tablename="event_outbox")
    second = make_outbox_model(schema="example_cache", tablename="event_outbox")

    assert first is second


def test_different_tables_get_different_models() -> None:
    a = make_outbox_model(schema="example_cache", tablename="outbox_a")
    b = make_outbox_model(schema="example_cache", tablename="outbox_b")

    assert a is not b
    assert a.__table__.fullname == "example_cache.outbox_a"
