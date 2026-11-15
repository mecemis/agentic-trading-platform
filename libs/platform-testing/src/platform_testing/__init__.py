"""Platform testing: shared fixtures, factories, and test utilities."""

from platform_testing.factories import (
    make_candle_event,
    make_intent_event,
    make_order_event,
    make_position_event,
)
from platform_testing.fixtures import mock_nats, mock_redis, simulation_clock

__all__ = [
    "make_candle_event",
    "make_intent_event",
    "make_order_event",
    "make_position_event",
    "mock_nats",
    "mock_redis",
    "simulation_clock",
]
