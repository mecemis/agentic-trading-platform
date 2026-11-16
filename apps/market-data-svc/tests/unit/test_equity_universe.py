"""The live equity universe is derived, not typed in."""

from __future__ import annotations

import pytest
from market_data_svc.equity_universe import resolve_equity_universe

pytestmark = pytest.mark.unit

CORE = ["AAPL", "MSFT", "NVDA"]


def test_core_alone_is_the_universe_when_nothing_else_is_pointed_at() -> None:
    assert resolve_equity_universe(core=CORE, limit=50) == CORE


def test_watched_and_scanned_names_join_the_core() -> None:
    # The whole point: a name the operator watches or the scanner ranks gets
    # bars without anyone editing a constant.
    out = resolve_equity_universe(core=CORE, watchlist=["IMVT"], squeeze=["BYND"], limit=50)
    assert out == ["AAPL", "MSFT", "NVDA", "IMVT", "BYND"]


def test_a_name_appearing_twice_is_tracked_once() -> None:
    out = resolve_equity_universe(core=CORE, watchlist=["NVDA", "IMVT"], squeeze=["IMVT"], limit=50)
    assert out == ["AAPL", "MSFT", "NVDA", "IMVT"]


def test_the_cap_drops_the_least_earned_names_first() -> None:
    # Order is the cap's meaning: core is a floor, an explicitly watched name
    # outranks a scanner name, and the scanner's own ranking is preserved.
    out = resolve_equity_universe(core=CORE, watchlist=["IMVT"], squeeze=["AAAA", "BBBB", "CCCC"], limit=5)
    assert out == ["AAPL", "MSFT", "NVDA", "IMVT", "AAAA"]


def test_the_core_survives_a_cap_smaller_than_itself() -> None:
    assert resolve_equity_universe(core=CORE, watchlist=["IMVT"], limit=2) == ["AAPL", "MSFT"]


def test_symbols_the_platform_cannot_carry_are_dropped() -> None:
    # A dot breaks NATS candle-subject tokenization; pair-shaped input is a
    # crypto symbol that wandered into the equity path.
    out = resolve_equity_universe(core=CORE, watchlist=["BRK.B", "BTC-USDT", "", "  imvt "], limit=50)
    assert out == ["AAPL", "MSFT", "NVDA", "IMVT"]


def test_limit_of_zero_means_no_ceiling_rather_than_no_symbols() -> None:
    out = resolve_equity_universe(core=CORE, watchlist=["IMVT"], limit=0)
    assert out == ["AAPL", "MSFT", "NVDA", "IMVT"]
