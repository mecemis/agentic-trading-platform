"""Venue trading-session state for the dashboard (equities roadmap E2.2).

One small read model behind ``GET /api/v1/candles/session``: is the venue
open right now, today's session bounds (early closes included), the
freshness anchors (previous close / next open), and how delayed the data
feed is by design. The dashboard renders this as the session chip +
"delayed ~15 min (SIP)" badge on equity charts; crypto venues answer as
24/7 with zero delay so the same endpoint serves every chart.

Pure calendar arithmetic — no DB, no exchange calls; callers pass time in.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from platform_models import EQUITY_EXCHANGES, get_calendar

#: Structural feed delay per venue, for the UI badge. Alpaca free-tier SIP
#: historical bars sit behind a ~15-minute restriction; our poll window
#: ends at now − 16 min (see adapters/alpaca.py). Informational — the
#: poller's own window math is configured independently.
DATA_DELAY_MINUTES_BY_EXCHANGE: dict[str, float] = {
    "alpaca": 16.0,
}

_NY_TZ = ZoneInfo("America/New_York")


def build_session_state(exchange: str, now: datetime) -> dict[str, Any]:
    """Session facts for *exchange* at *now* (UI read model)."""
    calendar = get_calendar(exchange)
    is_equity = exchange in EQUITY_EXCHANGES
    local_date = now.astimezone(_NY_TZ).date() if is_equity else now.astimezone(UTC).date()
    session = calendar.session_on(local_date)
    return {
        "exchange": exchange,
        "as_of": now.isoformat(),
        "is_24_7": not is_equity,
        "state": "open" if calendar.is_open(now) else "closed",
        "session": None
        if session is None
        else {
            "trading_date": session.trading_date.isoformat(),
            "open_at": session.open_at.isoformat(),
            "close_at": session.close_at.isoformat(),
            "is_early_close": session.is_early_close,
        },
        "previous_session_close": calendar.previous_session_close(now).isoformat(),
        "next_session_open": calendar.next_session_open(now).isoformat(),
        "data_delay_minutes": DATA_DELAY_MINUTES_BY_EXCHANGE.get(exchange, 0.0),
    }
