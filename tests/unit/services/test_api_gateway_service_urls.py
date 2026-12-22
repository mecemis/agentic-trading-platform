"""Every gateway service URL must point at the port that service is started on.

This is pinned by a test because getting it wrong is silent. ``evaluation``
pointed at 8010 — an exchange reconciler's port — and nothing failed loudly: the
request 404s, ``_safe_get`` catches it, and the response carries an error string
inside a field no page reads. It survived until someone happened to look.

``scripts/run_services.sh`` is the authority: it is what actually starts them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from api_gateway.service_urls import ServiceURLs

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[3]

#: ``ServiceURLs`` field → service name in ``run_services.sh``. Explicit rather than derived: the
#: two naming schemes genuinely differ (``position_sizing`` is
#: ``position sizing``), and a clever transform would paper over a typo
#: instead of failing on it.
_FIELD_TO_PROCESS = {
    "risk_engine": "risk-engine-svc",
    "strategy_registry": "strategy-registry-svc",
    "paper_execution": "paper-execution-svc",
    "portfolio_state": "portfolio-state-svc",
    "market_data": "market-data-svc",
    "evaluation": "evaluation-svc",
    "backtest_engine": "backtest-engine-svc",
    "llm_research": "llm-research-svc",
    "audit": "audit-svc",
    "notification": "notification-svc",
    "promotion": "promotion-svc",
    "narrative": "narrative-svc",
    "advisor": "advisor-agent",
    "strategy_runner": "strategy-runner-svc",
}

#: Started by the runner but not called through ``ServiceURLs``: the gateway itself.
_NOT_A_DOWNSTREAM = frozenset({"api-gateway"})

#: ``  "evaluation-svc|evaluation_svc.main:app|8009|0"``
_RUNNER_ENTRY = re.compile(r'"([a-z0-9-]+)\|[^|]+\|(\d+)\|[01]"')


def _runner_ports() -> dict[str, int]:
    runner = _REPO / "scripts" / "run_services.sh"
    return {name: int(port) for name, port in _RUNNER_ENTRY.findall(runner.read_text())}


def test_every_service_url_matches_the_port_the_runner_starts() -> None:
    ports = _runner_ports()
    assert ports, "no service entries parsed from scripts/run_services.sh"
    urls = ServiceURLs()

    mismatched: list[str] = []
    for field, process in _FIELD_TO_PROCESS.items():
        expected = ports.get(process)
        if expected is None:
            continue  # not shipped with this platform
        declared = int(getattr(urls, field).rsplit(":", 1)[1])
        if declared != expected:
            mismatched.append(f"{field}: declared {declared}, runner starts {process} on {expected}")

    assert not mismatched, "ServiceURLs disagrees with scripts/run_services.sh:\n  " + "\n  ".join(mismatched)


def test_no_two_services_share_a_port() -> None:
    """The failure mode that hid the last one: two fields, one port.

    A duplicate is not automatically wrong — but it means one service's traffic
    is reaching another's process, which is exactly what happened.
    """
    urls = ServiceURLs()
    seen: dict[str, str] = {}
    clashes: list[str] = []
    for field in _FIELD_TO_PROCESS:
        port = getattr(urls, field).rsplit(":", 1)[1]
        if port in seen:
            clashes.append(f"{seen[port]} and {field} both point at :{port}")
        seen[port] = field

    assert not clashes, "\n  ".join(clashes)


def test_every_process_the_runner_starts_has_a_service_url() -> None:
    """The gateway's health page pings ``ServiceURLs``; a process with no field is never seen."""
    started = set(_runner_ports()) - _NOT_A_DOWNSTREAM
    mapped = set(_FIELD_TO_PROCESS.values())

    assert started <= mapped, f"no ServiceURLs field for: {sorted(started - mapped)}"
    assert set(_FIELD_TO_PROCESS) == set(ServiceURLs.model_fields)
