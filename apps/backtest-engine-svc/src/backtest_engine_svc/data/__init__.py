"""Data loaders bridging market_data.* → the backtest engine.

Canonical home for the DB→engine candle/funding loader. Both the autonomous
learning-agent loop and the operator-triggered backtest worker import from here,
so there is exactly one implementation of the dedup/exchange-filter contract.
"""
