"""Operator candle-backfill capability for market-data-svc.

A durable, resumable, idempotent backfill of historical OHLCV candles from
Binance into ``market_data.candles``, driven by the
``market_data.candle_backfill_jobs`` table. Reuses the same insert path and
open-candle-drop rule as live ingestion, and yields to the live poller via a
shared Binance rate budget so live feeds always take priority.
"""
