"""audit-svc subscribes to every subject that carries audit records.

The risk engine publishes one ``risk.evaluation.completed`` record per
decision on its ``nats_audit_subject``. The AUDIT stream captures that
subject, but a record only reaches ``audit.events`` if audit-svc also
subscribes to it.
"""

from __future__ import annotations

import pytest
from audit_svc.service import AuditService
from risk_engine_svc.config import RiskEngineSettings

from platform_events.streams import Streams

pytestmark = pytest.mark.unit


def _matches(pattern: str, subject: str) -> bool:
    """NATS subject matching: ``*`` is one token, a trailing ``>`` is the rest."""
    pattern_tokens, subject_tokens = pattern.split("."), subject.split(".")
    for i, token in enumerate(pattern_tokens):
        if token == ">":
            return len(subject_tokens) > i
        if i >= len(subject_tokens) or token not in ("*", subject_tokens[i]):
            return False
    return len(pattern_tokens) == len(subject_tokens)


def test_matcher_follows_nats_wildcards() -> None:
    assert _matches("audit.>", "audit.admin.kill_switch")
    assert not _matches("audit.>", "audit")
    assert _matches("orders.*.filled.*", "orders.paper.filled.BTC")
    assert not _matches("risk.audit", "risk.audit.extra")


def test_risk_decision_audit_records_are_persisted() -> None:
    subject = RiskEngineSettings().nats_audit_subject

    assert any(_matches(pattern, subject) for pattern in AuditService.AUDIT_SUBJECTS), (
        f"audit-svc does not subscribe to {subject!r}; risk decisions are never stored"
    )


@pytest.mark.parametrize("subject", AuditService.AUDIT_SUBJECTS)
def test_every_subscription_binds_to_a_stream(subject: str) -> None:
    assert Streams.for_subject(subject) is not None
