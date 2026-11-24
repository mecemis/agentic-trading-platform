"""Unit tests for startup-time bucket-cap audit and Prometheus gauge updates.

Covers:
* _audit_bucket_caps_on_startup — warns when bucket over cap, logs info when under
* _update_bucket_gauge — gauge is set after create/update/retire
* bucket_utilisation() — correct aggregation from Strategy rows
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from strategy_registry_svc.service import (
    StrategyRegistryService,
)

from platform_risk.buckets import FAMILY_TO_BUCKET


@pytest.fixture(autouse=True)
def _dynamic_family(monkeypatch: pytest.MonkeyPatch) -> None:
    """No shipped family is high-turnover, so register one for the dynamic-bucket tests."""
    monkeypatch.setitem(FAMILY_TO_BUCKET, "scalping", "dynamic")


# ---------------------------------------------------------------------------
# Helpers — reuse the _FakeStrategy pattern from test_bucket_cap_enforcement
# ---------------------------------------------------------------------------


class _FakeStrategy:
    def __init__(self, strategy_id: str, family: str, max_allocation_pct: float, is_active: bool = True) -> None:
        self.strategy_id = strategy_id
        self.family = family
        self.max_allocation_pct = max_allocation_pct
        self.is_active = is_active


def _make_service_with_strategies(strategies: list[_FakeStrategy]) -> StrategyRegistryService:
    session = MagicMock()

    async def _fake_execute(*args, **kwargs):
        result = MagicMock()
        scalars = MagicMock()
        scalars.all = lambda: strategies
        result.scalars = lambda: scalars
        return result

    session.execute = AsyncMock(side_effect=_fake_execute)
    session.flush = AsyncMock()
    svc = StrategyRegistryService(session)
    svc._audit_tagged = True
    return svc


# ---------------------------------------------------------------------------
# bucket_utilisation() helper
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bucket_utilisation_active_only() -> None:
    """Only active strategies are counted in utilisation."""
    svc = _make_service_with_strategies(
        [
            _FakeStrategy("a", "tsmom", 30.0, True),
            _FakeStrategy("b", "momentum", 20.0, True),
            _FakeStrategy("c", "tsmom", 50.0, False),  # inactive — should not count
        ]
    )
    util = await svc.bucket_utilisation()
    assert util["conservative"] == pytest.approx(50.0)  # a(30) + b(20) = 50
    assert util["dynamic"] == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_bucket_utilisation_dynamic_bucket() -> None:
    """Dynamic-family strategies count in the dynamic bucket."""
    svc = _make_service_with_strategies(
        [
            _FakeStrategy("a", "tsmom", 40.0, True),
            _FakeStrategy("b", "scalping", 25.0, True),
        ]
    )
    util = await svc.bucket_utilisation()
    assert util["conservative"] == pytest.approx(40.0)
    assert util["dynamic"] == pytest.approx(25.0)


@pytest.mark.asyncio
async def test_bucket_utilisation_empty() -> None:
    """No active strategies → both buckets are 0."""
    svc = _make_service_with_strategies([])
    util = await svc.bucket_utilisation()
    assert util["conservative"] == pytest.approx(0.0)
    assert util["dynamic"] == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# _update_bucket_gauge()
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_bucket_gauge_sets_prometheus_values() -> None:
    """_update_bucket_gauge calls the Prometheus gauge for both buckets."""
    svc = _make_service_with_strategies(
        [
            _FakeStrategy("a", "tsmom", 45.0, True),
            _FakeStrategy("b", "scalping", 20.0, True),
        ]
    )

    with patch("strategy_registry_svc.service.strategy_registry_bucket_utilisation_pct") as mock_gauge:
        mock_labels = MagicMock()
        mock_gauge.labels.return_value = mock_labels

        await svc._update_bucket_gauge()

        # Should be called for both buckets
        calls = mock_gauge.labels.call_args_list
        buckets_called = {c.kwargs.get("bucket") or c.args[0] for c in calls}
        assert "conservative" in str(buckets_called) or any("conservative" in str(c) for c in calls)
        assert mock_labels.set.called


@pytest.mark.asyncio
async def test_update_bucket_gauge_swallows_errors() -> None:
    """_update_bucket_gauge errors don't propagate — mutations must not fail."""
    svc = _make_service_with_strategies([])

    with patch("strategy_registry_svc.service.strategy_registry_bucket_utilisation_pct") as mock_gauge:
        mock_gauge.labels.side_effect = RuntimeError("prometheus unavailable")

        # Should not raise
        await svc._update_bucket_gauge()


# ---------------------------------------------------------------------------
# _audit_bucket_caps_on_startup
# ---------------------------------------------------------------------------


def _make_patched_audit(
    utilisation: dict[str, float],
    caps: dict[str, str] | None = None,
):
    """Context manager that patches _audit_bucket_caps_on_startup dependencies.

    Patches platform_config.get_session (the source of the local import in main.py)
    and StrategyRegistryService.bucket_utilisation.
    """
    if caps is None:
        caps = {"CAPITAL_ALLOCATION_BUCKET_CAP_CONSERVATIVE": "70.0", "CAPITAL_ALLOCATION_BUCKET_CAP_DYNAMIC": "30.0"}

    async def fake_bucket_utilisation(svc_self):
        return utilisation

    mock_session_ctx = MagicMock()
    mock_session = MagicMock()
    mock_session_ctx.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session_ctx.__aexit__ = AsyncMock(return_value=False)

    return (
        mock_session_ctx,
        fake_bucket_utilisation,
        caps,
    )


@pytest.mark.asyncio
async def test_startup_audit_warns_when_over_cap(capsys) -> None:
    """When the bucket is over cap at startup, a WARNING is emitted (via structlog)."""
    from strategy_registry_svc.main import _audit_bucket_caps_on_startup

    mock_session_ctx, fake_util, caps_env = _make_patched_audit({"conservative": 200.0, "dynamic": 0.0})

    with (
        patch("platform_config.get_session", return_value=mock_session_ctx),
        patch.object(StrategyRegistryService, "bucket_utilisation", new=fake_util),
        patch("platform_observability.metrics.strategy_registry_bucket_utilisation_pct"),
        patch.dict("os.environ", caps_env),
    ):
        await _audit_bucket_caps_on_startup()

    # structlog outputs to stdout — verify the warning event was emitted
    captured = capsys.readouterr()
    assert "bucket_cap_over_at_startup" in captured.out, (
        f"Expected 'bucket_cap_over_at_startup' in output, got:\n{captured.out}"
    )
    assert "conservative" in captured.out


@pytest.mark.asyncio
async def test_startup_audit_no_warning_when_within_cap(capsys) -> None:
    """When buckets are within cap at startup, no over-cap WARNING is emitted."""
    from strategy_registry_svc.main import _audit_bucket_caps_on_startup

    mock_session_ctx, fake_util, caps_env = _make_patched_audit({"conservative": 50.0, "dynamic": 10.0})

    with (
        patch("platform_config.get_session", return_value=mock_session_ctx),
        patch.object(StrategyRegistryService, "bucket_utilisation", new=fake_util),
        patch("platform_observability.metrics.strategy_registry_bucket_utilisation_pct"),
        patch.dict("os.environ", caps_env),
    ):
        await _audit_bucket_caps_on_startup()

    captured = capsys.readouterr()
    assert "bucket_cap_over_at_startup" not in captured.out, (
        f"Unexpected over-cap warning when within cap:\n{captured.out}"
    )


@pytest.mark.asyncio
async def test_startup_audit_swallows_errors() -> None:
    """Audit errors don't crash the service — they are swallowed."""
    from strategy_registry_svc.main import _audit_bucket_caps_on_startup

    # Make bucket_utilisation raise
    async def raising_util(svc_self):
        raise RuntimeError("db unavailable")

    mock_session_ctx = MagicMock()
    mock_session = MagicMock()
    mock_session_ctx.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session_ctx.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("platform_config.get_session", return_value=mock_session_ctx),
        patch.object(StrategyRegistryService, "bucket_utilisation", new=raising_util),
    ):
        # Should not raise — audit is best-effort
        await _audit_bucket_caps_on_startup()


@pytest.mark.asyncio
async def test_startup_audit_sets_prometheus_gauge() -> None:
    """Startup audit sets the Prometheus gauge initial values."""
    from strategy_registry_svc.main import _audit_bucket_caps_on_startup

    mock_session_ctx, fake_util, caps_env = _make_patched_audit({"conservative": 92.0, "dynamic": 5.0})

    with (
        patch("platform_config.get_session", return_value=mock_session_ctx),
        patch.object(StrategyRegistryService, "bucket_utilisation", new=fake_util),
        patch("platform_observability.metrics.strategy_registry_bucket_utilisation_pct") as mock_gauge,
        patch.dict("os.environ", caps_env),
    ):
        mock_labels = MagicMock()
        mock_gauge.labels.return_value = mock_labels

        await _audit_bucket_caps_on_startup()

        # Gauge.labels() called at least once per bucket
        assert mock_gauge.labels.call_count >= 2
        assert mock_labels.set.called
