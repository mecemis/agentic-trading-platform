"""Service URLs for inter-service communication.

Static service discovery for MVP. In production, this would be replaced
by DNS-based discovery (e.g., Kubernetes service names) or a service registry.
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class ServiceURLs(BaseSettings):
    """Base URLs for all downstream services.

    Each URL points to the root of a service. Route paths are appended
    by the caller. Override via environment-specific configuration.

    Ports here are the ones ``ecosystem.config.cjs`` actually starts the
    services on, and a test pins them to it. They drifted once — ``evaluation``
    pointed at 8010, which is reconciliation-svc — and nothing failed loudly: the
    call 404s, ``_safe_get`` swallows it, and the payload carries an error string
    no page reads. A wrong port here is silent by construction, so it needs a
    test rather than vigilance.

    Each URL can be overridden with ``SERVICE_URL_<NAME>`` (for example
    ``SERVICE_URL_MARKET_DATA``) when services run on non-default ports.
    """

    model_config = SettingsConfigDict(env_prefix="SERVICE_URL_", frozen=True)

    risk_engine: str = "http://localhost:8006"
    position_sizing: str = "http://localhost:8005"
    strategy_registry: str = "http://localhost:8012"
    paper_execution: str = "http://localhost:8008"
    live_execution: str = "http://localhost:8007"
    portfolio_state: str = "http://localhost:8017"
    market_data: str = "http://localhost:8001"
    feature_engine: str = "http://localhost:8002"
    evaluation: str = "http://localhost:8009"
    backtest_engine: str = "http://localhost:8013"
    llm_research: str = "http://localhost:8020"
    audit: str = "http://localhost:8014"
    chart_bot: str = "http://localhost:8018"
    # Serves the read-only holdings view (venues this deployment can look at but
    # not trade on).
    reconciliation: str = "http://localhost:8010"
