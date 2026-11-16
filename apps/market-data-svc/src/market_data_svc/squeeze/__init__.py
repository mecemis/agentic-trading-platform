"""Squeeze Radar — short-squeeze / long-flush evidence and probability.

Observation-only dashboard tooling, same posture as ``levels`` and
``watchlist``: bounded reads on ``market_data`` tables, no exchange calls on
the request path, no events, **nothing on the capital path**.

That last clause is a hard constraint, not a default. This package must not be
read by position-sizing, risk, strategy-decision, capital-allocation, hedge
overlay, chart bots, or any backtest, and must not publish on ``signals.*``.
The reason is recorded in ``docs/research/2026-08-07-squeeze-radar-h0-brief.md``
§7: prior work already tested the tradable version of this idea and killed it
(``2026-06-25-derivatives-positioning-data-spec.md`` §8 — the "leveraged
breakout continues" quadrant has *negative* forward returns;
``2026-07-02-ls-ratio-extremes-h0.md`` — positioning extremes give no standalone
trigger). What survives is an operator intelligence surface, and it is governed
by forecast-quality gates (calibration, discrimination, stability) rather than
P&L gates. Making it capital-bearing would require its own strategy-family
brief running the full H0–H7 suite from scratch.

Layering follows ``levels``: ``logic`` is pure and stdlib-only, ``model``
applies a calibrated artifact when one exists, ``repository`` owns SQL,
``scorer`` is the background sweep, ``routes`` is the HTTP shell.
"""
