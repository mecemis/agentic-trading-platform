"""Correctness tests — enforce platform-wide invariants that must never break.

These tests guard structural invariants (look-ahead bias, schema compatibility,
idempotency, outbox atomicity) that, if violated, silently corrupt trading
decisions. They run in CI via ``make check-lookahead`` and the dedicated
correctness job. Failures here are BLOCKING — they indicate a class of bug
that cannot be tolerated in a profit-seeking trading system.
"""
