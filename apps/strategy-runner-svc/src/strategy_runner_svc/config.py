"""Configuration for the paper strategy runner."""

from platform_config.settings import PlatformSettings


class RunnerSettings(PlatformSettings):
    """Strategy runner settings (env prefix ``STRATEGY_RUNNER_``)."""

    model_config = {"env_prefix": "STRATEGY_RUNNER_"}

    #: Run the decision loop. Off only for a process that serves the read API alone.
    loop_enabled: bool = True
    #: Decisions survive a restart (``strategy_runner.decisions``); off only for a throwaway run.
    use_postgres_store: bool = True
    #: A tick runs on every closed candle and at least this often.
    poll_seconds: float = 60.0
    #: Wait after a candle closes so the aggregated intervals see it too.
    settle_seconds: float = 3.0

    strategy_registry_url: str = "http://localhost:8012"
    market_data_url: str = "http://localhost:8001"
    portfolio_state_url: str = "http://localhost:8017"
    risk_engine_url: str = "http://localhost:8006"
    downstream_timeout_seconds: float = 10.0

    #: Write routes (clear barriers, close a position) need an operator token.
    auth_required: bool = True

    rate_limit_requests: int = 120
    rate_limit_window_seconds: float = 60.0
