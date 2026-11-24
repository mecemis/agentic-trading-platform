"""Squeeze Radar — short-squeeze / long-flush evidence and probability.

Observation-only dashboard tooling, same posture as ``levels`` and
``watchlist``: bounded reads on ``market_data`` tables, no exchange calls on
the request path, no events, **nothing on the capital path**.

That last clause is a hard constraint, not a default. This package must not be
read by sizing, risk, strategy selection or any backtest, and must not
publish on ``signals.*``.
The reason: the tradable version of this idea was tested and did not hold up
(the "leveraged
breakout continues" quadrant has *negative* forward returns, and positioning
extremes give no standalone trigger). What survives is an operator intelligence surface, and it is governed
by forecast-quality gates (calibration, discrimination, stability) rather than
P&L gates. Making it capital-bearing would require its own strategy-family
brief running the full H0–H7 suite from scratch.

Layering follows ``levels``: ``logic`` is pure and stdlib-only, ``model``
applies a calibrated artifact when one exists, ``repository`` owns SQL,
``scorer`` is the background sweep, ``routes`` is the HTTP shell.
"""
