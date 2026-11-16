"""Watchlist — observation-only pair tracking against stored candles.

Adds a pair with an immutable entry price (freshest stored candle close),
then tracks last price, extremes since added, and the derived pct fields.
Updates ride on reads: each list/refresh advances a persisted candle
cursor, so there is no polling loop and no extra exchange traffic.

Off the capital path by design — no NATS, no events, DB + HTTP only.
"""
