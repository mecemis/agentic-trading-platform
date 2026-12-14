"""Configuration for llm-research-svc.

All settings use the ``LLM_RESEARCH_`` env prefix (e.g.
``LLM_RESEARCH_CONFIDENCE_MIN=0.75``). Inherits infra fields
(``nats_url``, ``database_url``, ``redis_url``, ``trading_env`` ...) from
:class:`~platform_config.settings.PlatformSettings`.
"""

from __future__ import annotations

from typing import Literal

from platform_config.settings import PlatformSettings

# Free-first crypto news RSS feeds. Keyless, no cost — matches narrative-svc's
# free-first philosophy. Paid/keyed sources (CryptoPanic) are opt-in below.
_DEFAULT_RSS = ",".join(
    (
        "https://www.coindesk.com/arc/outboundfeeds/rss/",
        "https://cointelegraph.com/rss",
        "https://www.theblock.co/rss.xml",
    )
)

# Feeds for the news STORE (the same keyless crypto set).
_DEFAULT_NEWS_FEEDS = _DEFAULT_RSS

# Default context/outcome universe — mirrors the production fleet symbols.
_DEFAULT_SYMBOLS = "BTC-USDT,ETH-USDT,SOL-USDT,BNB-USDT,DOGE-USDT,AVAX-USDT,ADA-USDT"


class LLMResearchSettings(PlatformSettings):
    """Settings for the advisory LLM event-risk research layer."""

    model_config = {"env_prefix": "LLM_RESEARCH_"}

    # --- Lifecycle ---
    enabled: bool = True
    cycle_interval_s: int = 300  # one ingest→classify→publish cycle every 5 min
    # Max candidates classified per cycle — bounds the LLM-call / GPU burst on a
    # shared node (esp. the first cycle, when the whole RSS backlog is fresh).
    # Structured events (unlocks) are processed before news. 0 = unlimited.
    max_candidates_per_cycle: int = 15

    # --- Shadow safety (HARD guard) ---
    # When True (default, and the only supported v1 value) the publisher may
    # ONLY emit on the shadow subject with envelope environment="shadow".
    # Flipping this to False is a deliberate, gated promotion step — see the
    # plan's "Merge point". Nothing consumes the shadow subject.
    shadow_only: bool = True

    # --- LLM ---
    # Default backend (every one is a LangChain chat model, see ``llm.providers``):
    #   "ollama"    -> local model, free, no key. Always available.
    #   "anthropic" -> Claude with an API key.
    #   "openai"    -> OpenAI, or any OpenAI-compatible server via openai_base_url.
    #   "cli"       -> the Claude Code CLI on the operator's own login.
    #   "codex"     -> the OpenAI Codex CLI on the operator's own login.
    # The others are offered next to Ollama once configured; the dashboard can
    # switch between every backend that is available.
    llm_backend: Literal["ollama", "anthropic", "openai", "cli", "codex"] = "ollama"
    llm_timeout_s: int = 120

    # Ollama (local) backend.
    ollama_base_url: str = "http://localhost:11434"
    # In Ollama the ``:14b`` tag is the instruct build. One model serves both the
    # classify and self-critique passes (both are free locally).
    ollama_model: str = "qwen2.5:14b"
    # Models the dashboard may switch between. Local models only — cloud Ollama
    # models don't enforce format=schema structured output. Comma-separated.
    allowed_models: str = "qwen2.5:7b,qwen2.5:14b,qwen2.5:3b"

    # OpenAI / OpenAI-compatible backend. Offered when a key (or a base URL for
    # a keyless local server) AND at least one model are set. The first model is
    # the default. Use "prompt" for endpoints without JSON-schema response format.
    openai_api_key: str = ""  # empty -> OPENAI_API_KEY from the environment
    openai_base_url: str = ""  # empty -> api.openai.com
    openai_models: str = ""  # comma-separated, e.g. the models your endpoint serves
    openai_structured_output: Literal["json_schema", "prompt"] = "json_schema"

    # Claude Code CLI backend: no API key, uses the CLI's own login. Opt-in, and
    # offered only when the executable is found. Model aliases keep the cost
    # metric at 0, which matches a subscription.
    claude_cli_enabled: bool = False
    claude_cli_path: str = "claude"
    claude_cli_models: str = "sonnet,opus,haiku"
    # A CLI call is an agent process start plus generation; real analysis
    # prompts have taken 85-93 s, too close to the generic llm_timeout_s.
    claude_cli_timeout_s: int = 300

    # OpenAI Codex CLI backend: no API key, uses `codex login`. Opt-in, and
    # offered only when the executable is found. "default" leaves --model out so
    # the CLI picks its own; add model ids comma-separated to make them
    # selectable. Calls can run for minutes, hence the own, longer budget.
    codex_cli_enabled: bool = False
    codex_cli_path: str = "codex"
    codex_cli_models: str = "default"
    codex_cli_timeout_s: int = 600
    codex_reasoning_effort: Literal["minimal", "low", "medium", "high", "xhigh"] = "low"

    # Anthropic backend. The research classifier keeps its two-pass split: a
    # fast model classifies, a stronger one critiques. Operator analyses default
    # to ``anthropic_default_model``.
    classify_model: str = "claude-haiku-5-5"
    critique_model: str = "claude-opus-5-5"
    anthropic_default_model: str = "claude-opus-5-5"
    anthropic_api_key: str = ""  # empty -> ANTHROPIC_API_KEY from the environment
    # Models the dashboard may pick for the Anthropic backend.
    anthropic_models: str = "claude-opus-5-5,claude-sonnet-5-5,claude-haiku-5-5"
    # Reasoning effort (output_config.effort); None keeps each model's default.
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None

    prompt_version: str = "v1"
    llm_max_output_tokens: int = 1024

    # --- Validation gateway ---
    confidence_min: float = 0.7  # drop signals below this calibrated confidence
    staleness_ttl_s: int = 86400  # drop events older than 24h at decision time
    # Per (symbol, event_type) rate limit — LLM-storm guard.
    rate_limit_window_s: int = 3600
    rate_limit_max: int = 3

    # --- Ingestion sources ---
    news_rss_urls: str = _DEFAULT_RSS  # comma-separated; see news_rss_url_list
    cryptopanic_api_key: str = ""  # empty -> CryptoPanic adapter disabled (free-first)
    symbols: str = _DEFAULT_SYMBOLS  # comma-separated context/outcome universe

    # --- Calibration (outcome labeler) ---
    outcome_horizon_hours: int = 24
    adverse_move_threshold_pct: float = 0.05  # "was a >=5% adverse move realized?"

    # --- News feature (Finviz index → news schema; research/operator tooling only) ---
    news_enabled: bool = True
    news_poll_interval_s: int = 420  # one index poll per 7 min (keep within 5-10 min)
    news_finviz_url: str = "https://finviz.com/news?v=5"
    # Optional SECOND Finviz index for stock/market news rows carrying
    # /quote.ashx?t= ticker badges (equities lane E2.4). Empty = disabled;
    # verify the page renders news_table-row markup before enabling.

    # Additional RSS/Atom feeds ingested into the same news store (comma-separated,
    # empty disables). Distinct from `news_rss_urls`, which feeds the research
    # classifier pipeline, not the news store.
    news_feed_urls: str = _DEFAULT_NEWS_FEEDS
    # Honest, identifiable UA — robots.txt is additionally checked at runtime.
    news_user_agent: str = "agentic-trading-platform-news/0.1 (research tooling)"
    news_min_request_interval_s: float = 1.0  # politeness: min gap between ANY two outbound requests
    news_fetch_content: bool = True  # extract article bodies from the original publishers
    news_content_max_per_cycle: int = 8  # bound publisher fetches per cycle
    news_content_timeout_s: int = 15
    news_content_max_bytes: int = 2_000_000
    news_analysis_poll_s: int = 5  # queue poll cadence for operator-requested analyses
    news_analysis_max_attempts: int = 2
    # Reclaim 'running' rows older than this (orphaned by a restart mid-call).
    # Must exceed the slowest backend budget + slack.
    news_analysis_stale_running_s: int = 900
    news_analysis_model: str = ""  # empty -> the backend's default model
    news_analysis_max_tokens: int = 2048
    news_list_max_limit: int = 100

    # --- Market analysis (per-pair chart AI read; operator tooling only) ---
    # Levels come from market-data-svc over HTTP so the AI reasons about the
    # exact numbers the operator's chart shows.
    market_data_url: str = "http://localhost:8001"
    market_analysis_max_tokens: int = 1600

    # --- Hardening (parity with other services) ---
    rate_limit_requests: int = 60
    rate_limit_window_seconds: float = 60.0
    auth_required: bool = True

    @property
    def news_rss_url_list(self) -> list[str]:
        """Parse the comma-separated RSS list into clean URLs."""
        return [u.strip() for u in self.news_rss_urls.split(",") if u.strip()]

    @property
    def news_feed_url_list(self) -> list[str]:
        """Parse the comma-separated news-store feed list into clean URLs."""
        return [u.strip() for u in self.news_feed_urls.split(",") if u.strip()]

    @property
    def symbol_list(self) -> list[str]:
        """Parse the comma-separated symbol universe."""
        return [s.strip() for s in self.symbols.split(",") if s.strip()]

    @property
    def ollama_default_model(self) -> str:
        """Ollama's default in the backend registry: the news-analysis model when set."""
        return self.news_analysis_model or self.ollama_model

    @property
    def allowed_model_list(self) -> list[str]:
        """Parse the comma-separated dashboard-switchable model list."""
        return _split(self.allowed_models)

    @property
    def openai_model_list(self) -> list[str]:
        return _split(self.openai_models)

    @property
    def claude_cli_model_list(self) -> list[str]:
        return _split(self.claude_cli_models)

    @property
    def codex_cli_model_list(self) -> list[str]:
        return _split(self.codex_cli_models)


def _split(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]
