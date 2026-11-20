"""Configuration for llm-research-svc.

All settings use the ``LLM_RESEARCH_`` env prefix (e.g.
``LLM_RESEARCH_CONFIDENCE_MIN=0.75``). Inherits infra fields
(``nats_url``, ``database_url``, ``redis_url``, ``trading_env`` ...) from
:class:`~platform_config.settings.PlatformSettings`.
"""

from __future__ import annotations

from typing import Literal

from pydantic import AliasChoices, Field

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

# Feeds for the news STORE. The crypto set above plus US-equity market news,
# which the equity sector page reads: "which sectors will gain" is partly a
# question about what is being written about, and the price data cannot answer
# it. Kept separate from `_DEFAULT_RSS` so the crypto research classifier is not
# fed equity copy it was never calibrated on. Both hosts are robots-checked at
# runtime like every other feed, so a tightened policy refuses itself.
_DEFAULT_NEWS_FEEDS = ",".join(
    (
        _DEFAULT_RSS,
        "https://feeds.a.dj.com/rss/RSSMarketsMain.xml",
        "https://www.cnbc.com/id/100003114/device/rss/rss.html",
    )
)

# Default context/outcome universe — mirrors the production fleet symbols.
_DEFAULT_SYMBOLS = "BTC-USDT,ETH-USDT,SOL-USDT,BNB-USDT,DOGE-USDT,AVAX-USDT,ADA-USDT"
# US-equity news universe (equities lane E2.4) — mirrors the market-data
# Alpaca universe v1 (roadmap E1.4; BRK.B excluded per decision D6).
_DEFAULT_EQUITY_SYMBOLS = (
    "AAPL,MSFT,NVDA,AMZN,GOOGL,META,TSLA,AVGO,ORCL,JPM,V,UNH,XOM,LLY,MA,HD,PG,"
    "COST,JNJ,ABBV,CRM,MRK,BAC,NFLX,AMD,KO,PEP,WMT,DIS"
)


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
    # Backend:
    #   "ollama" (default) -> local model, free, no API key (cost-conscious).
    #   "cli"              -> Claude Code CLI (`claude -p`) using operator auth.
    #   "anthropic"        -> Anthropic SDK with an API key.
    llm_backend: Literal["ollama", "cli", "anthropic"] = "ollama"
    llm_timeout_s: int = 120

    # Ollama (local) backend.
    ollama_base_url: str = "http://localhost:11434"
    # In Ollama the ``:14b`` tag is the instruct build. One model serves both the
    # classify and self-critique passes (both are free locally).
    ollama_model: str = "qwen2.5:14b"
    # Models the dashboard may switch between. Local models only — cloud Ollama
    # models don't enforce format=schema structured output. Comma-separated.
    allowed_models: str = "qwen2.5:7b,qwen2.5:14b,qwen2.5:3b"

    # Claude CLI backend.
    claude_cli_path: str = "claude"
    # Models the dashboard may pick for the Claude CLI backend (comma-separated).
    cli_models: str = "claude-haiku-4-5-20251001,claude-sonnet-5,claude-opus-4-8"

    # Codex CLI backend (OpenAI, operator auth — no API key handled here).
    # "default" = let the CLI use its configured default model; the rest are
    # dashboard-selectable ids (extend via LLM_RESEARCH_CODEX_MODELS when new
    # Codex models ship — there is no CLI command that lists them).
    # Codex exec is agentic and routinely exceeds the generic llm timeout,
    # hence its own budget.
    codex_cli_path: str = "codex"
    codex_models: str = "default,gpt-5.6-sol,gpt-5.6-terra,gpt-5.6-luna,gpt-5.5"
    codex_timeout_s: int = 600
    # The Claude CLI is an agent process, not an API call, and pays a startup
    # cost per invocation on top of generation. A real analysis prompt measured
    # 85-93s on this node against the generic 120s budget — close enough that an
    # ordinary slow run times out, and a timeout surfaces as an empty message
    # because TimeoutError has no text. Given its own budget for the same reason
    # codex has one.
    claude_cli_timeout_s: int = 300

    # Cloudflare Workers AI backend (REST). Available only when BOTH creds
    # are set (LLM_RESEARCH_CLOUDFLARE_ACCOUNT_ID / _API_TOKEN).
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = ""
    cloudflare_models: str = "@cf/meta/llama-3.3-70b-instruct-fp8-fast,@cf/openai/gpt-oss-120b"

    # Anthropic SDK backend. Pinned ids for reproducibility (Haiku classify /
    # Opus critique). Only used when llm_backend="anthropic".
    classify_model: str = "claude-haiku-4-5-20251001"
    critique_model: str = "claude-opus-4-8"
    anthropic_api_key: str = ""  # empty -> SDK reads ANTHROPIC_API_KEY
    # Models the dashboard may pick for the Anthropic API backend.
    anthropic_models: str = "claude-haiku-4-5-20251001,claude-sonnet-5,claude-opus-4-8"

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
    #: Deliberately empty. Finviz's stock news pages parse (the row markup is
    #: identical) but carry NO ticker badges — checked directly: the crypto
    #: index links /crypto_charts?t=…, the stock index links nothing. Enabling
    #: this would ingest headlines that can never attach to a symbol, which is
    #: the untagged-noise state equity news was already stuck in. Equity news
    #: comes from the Alpaca source below, which is tagged at the source.
    news_finviz_stock_url: str = ""

    # --- Alpaca news (US equities) ------------------------------------------
    #: Symbol-tagged US-equity news, batched by symbol, free with the same keys
    #: the platform already uses for bars. Inert without keys.
    news_alpaca_enabled: bool = True
    #: One credential, several consumers. market-data already holds Alpaca keys
    #: for bars; copying them under a second prefix would mean two places to
    #: rotate and one to forget. The alias chain reads a news-specific override
    #: first, then the shared/market-data names already present in the
    #: environment, so this service needs no new secret to start working.
    news_alpaca_api_key_id: str = Field(
        default="",
        validation_alias=AliasChoices(
            "LLM_RESEARCH_NEWS_ALPACA_API_KEY_ID",
            "ALPACA_API_KEY_ID",
            "MARKET_DATA_ALPACA_API_KEY_ID",
        ),
    )
    news_alpaca_api_secret_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "LLM_RESEARCH_NEWS_ALPACA_API_SECRET_KEY",
            "ALPACA_API_SECRET_KEY",
            "MARKET_DATA_ALPACA_API_SECRET_KEY",
        ),
    )
    news_alpaca_base_url: str = "https://data.alpaca.markets"
    #: How far back each cycle looks. Comfortably wider than the poll interval
    #: so a slow or skipped cycle does not leave a hole.
    news_alpaca_lookback_minutes: float = 240.0
    news_alpaca_limit_per_page: int = 50
    #: How often the equity universe is re-read from the instrument registry.
    news_equity_universe_ttl_s: float = 900.0
    # Equity tickers resolvable from explicit badges (never free text).
    equity_symbols: str = _DEFAULT_EQUITY_SYMBOLS
    # Additional RSS/Atom feeds ingested into the same news store (comma-separated,
    # empty disables). Distinct from `news_rss_urls`, which feeds the research
    # classifier pipeline, not the news store.
    news_feed_urls: str = _DEFAULT_NEWS_FEEDS
    # Honest, identifiable UA — robots.txt is additionally checked at runtime.
    news_user_agent: str = "cryptoplatformNewsBot/0.1 (research tooling; contact: ops)"
    news_min_request_interval_s: float = 1.0  # politeness: min gap between ANY two outbound requests
    news_fetch_content: bool = True  # extract article bodies from the original publishers
    news_content_max_per_cycle: int = 8  # bound publisher fetches per cycle
    news_content_timeout_s: int = 15
    news_content_max_bytes: int = 2_000_000
    news_analysis_poll_s: int = 5  # queue poll cadence for operator-requested analyses
    news_analysis_max_attempts: int = 2
    # Reclaim 'running' rows older than this (orphaned by a restart mid-call).
    # Must exceed the slowest backend budget (codex_timeout_s=600) + slack.
    news_analysis_stale_running_s: int = 900
    news_analysis_model: str = ""  # empty -> the backend's default model
    news_analysis_max_tokens: int = 2048
    news_list_max_limit: int = 100

    # --- Market analysis (per-pair chart AI read; operator tooling only) ---
    # Levels come from market-data-svc over HTTP so the AI reasons about the
    # exact numbers the operator's chart shows.
    market_data_url: str = "http://localhost:8001"
    market_analysis_max_tokens: int = 1600

    # --- Bot plans (chart-activated bot proposals; operator tooling only) ---
    # Ladders carry more structure than an analysis read, so the budget is
    # slightly larger than market_analysis_max_tokens.
    bot_plan_max_tokens: int = 2000
    # Estimated fee rates the reward/risk floor is charged against so a tight,
    # fee-negative ladder is rejected at generation (not just flagged in the
    # dashboard preview). Mirror chart-bot-svc's sim cost model.
    bot_plan_maker_fee_bps: float = 2.0
    bot_plan_stop_exit_fee_bps: float = 10.0  # taker 5 + slippage 5 on a stop-out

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
    def equity_symbol_list(self) -> list[str]:
        """Parse the comma-separated equity news universe."""
        return [s.strip() for s in self.equity_symbols.split(",") if s.strip()]

    @property
    def allowed_model_list(self) -> list[str]:
        """Parse the comma-separated dashboard-switchable model list."""
        return [m.strip() for m in self.allowed_models.split(",") if m.strip()]
