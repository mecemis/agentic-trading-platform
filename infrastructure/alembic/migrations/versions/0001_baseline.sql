-- Baseline schema. One statement per block, separated by a line containing only ';;'.

CREATE EXTENSION IF NOT EXISTS timescaledb
;;
CREATE EXTENSION IF NOT EXISTS pgcrypto
;;
SET statement_timeout = 0
;;
CREATE SCHEMA audit
;;
CREATE SCHEMA backtest
;;
CREATE SCHEMA evaluation
;;
CREATE SCHEMA market_data
;;
CREATE SCHEMA narrative
;;
CREATE SCHEMA news
;;
CREATE SCHEMA portfolio
;;
CREATE SCHEMA research
;;
CREATE SCHEMA strategies
;;
CREATE SCHEMA trading
;;
CREATE FUNCTION audit.flag_manual_evaluation_insert() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE
            v_is_manual BOOLEAN;
        BEGIN
            v_is_manual := (
                NEW.extended_metrics IS NOT NULL
                AND NEW.extended_metrics ? 'manual_entry'
                AND (NEW.extended_metrics->>'manual_entry')::boolean = true
            );
            IF v_is_manual THEN
                INSERT INTO audit.events (
                    event_id, event_type, source, environment,
                    actor, action, target, payload, created_at
                )
                VALUES (
                    gen_random_uuid()::text,
                    'evaluation_reports.manual_insert',
                    'db_trigger:flag_manual_evaluation_insert',
                    NEW.environment,
                    current_user,
                    'INSERT',
                    NEW.id::text,
                    jsonb_build_object(
                        'strategy_id', NEW.strategy_id,
                        'evaluation_type', NEW.evaluation_type,
                        'total_trades', NEW.total_trades,
                        'net_pnl', NEW.net_pnl,
                        'sharpe_ratio', NEW.sharpe_ratio,
                        'period_start', NEW.period_start::text,
                        'period_end', NEW.period_end::text,
                        'is_degraded', NEW.is_degraded,
                        'extended_metrics', NEW.extended_metrics
                    ),
                    NOW()
                );
            END IF;
            RETURN NEW;
        END;
        $$
;;
CREATE FUNCTION audit.log_strategies_governance_change() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE
            v_source      TEXT := COALESCE(current_setting('app.audit_source', true), 'direct_sql');
            v_actor       TEXT := COALESCE(current_setting('app.audit_actor', true), current_user);
            v_environment TEXT := COALESCE(current_setting('app.environment', true), 'unknown');
            v_changed     JSONB := '{}'::jsonb;
        BEGIN
            -- Build delta object only for columns that actually changed.
            IF NEW.is_active IS DISTINCT FROM OLD.is_active THEN
                v_changed := v_changed || jsonb_build_object('is_active',
                    jsonb_build_object('old', OLD.is_active, 'new', NEW.is_active));
            END IF;
            IF NEW.current_stage IS DISTINCT FROM OLD.current_stage THEN
                v_changed := v_changed || jsonb_build_object('current_stage',
                    jsonb_build_object('old', OLD.current_stage, 'new', NEW.current_stage));
            END IF;
            IF NEW.deactivation_reason IS DISTINCT FROM OLD.deactivation_reason THEN
                v_changed := v_changed || jsonb_build_object('deactivation_reason',
                    jsonb_build_object('old', OLD.deactivation_reason, 'new', NEW.deactivation_reason));
            END IF;
            IF NEW.regime_compatibility IS DISTINCT FROM OLD.regime_compatibility THEN
                v_changed := v_changed || jsonb_build_object('regime_compatibility',
                    jsonb_build_object('old', OLD.regime_compatibility, 'new', NEW.regime_compatibility));
            END IF;
            IF NEW.parameters IS DISTINCT FROM OLD.parameters THEN
                v_changed := v_changed || jsonb_build_object('parameters',
                    jsonb_build_object('old', OLD.parameters, 'new', NEW.parameters));
            END IF;
            IF NEW.max_allocation_pct IS DISTINCT FROM OLD.max_allocation_pct THEN
                v_changed := v_changed || jsonb_build_object('max_allocation_pct',
                    jsonb_build_object('old', OLD.max_allocation_pct, 'new', NEW.max_allocation_pct));
            END IF;
            IF NEW.watchdog_pnl_anchor IS DISTINCT FROM OLD.watchdog_pnl_anchor THEN
                v_changed := v_changed || jsonb_build_object('watchdog_pnl_anchor',
                    jsonb_build_object('old', OLD.watchdog_pnl_anchor, 'new', NEW.watchdog_pnl_anchor));
            END IF;

            -- If no governance column changed, this UPDATE was something else
            -- (e.g. updated_at touch by ON UPDATE trigger). Skip the audit row.
            IF v_changed = '{}'::jsonb THEN
                RETURN NEW;
            END IF;

            INSERT INTO audit.events (
                event_id, event_type, source, environment,
                actor, action, target, payload, created_at
            )
            VALUES (
                gen_random_uuid()::text,
                'strategies.governance_change',
                'db_trigger:log_strategies_governance_change',
                v_environment,
                v_actor,
                'UPDATE',
                NEW.strategy_id,
                jsonb_build_object(
                    'source', v_source,
                    'changed', v_changed,
                    'strategy_id', NEW.strategy_id,
                    'family', NEW.family
                ),
                NOW()
            );
            RETURN NEW;
        END;
        $$
;;
CREATE TABLE market_data.candles (
    id bigint NOT NULL,
    exchange character varying(32) NOT NULL,
    symbol character varying(32) NOT NULL,
    "interval" character varying(8) NOT NULL,
    open_time timestamp with time zone NOT NULL,
    close_time timestamp with time zone NOT NULL,
    open numeric(20,8) NOT NULL,
    high numeric(20,8) NOT NULL,
    low numeric(20,8) NOT NULL,
    close numeric(20,8) NOT NULL,
    volume numeric(20,8) NOT NULL,
    quote_volume numeric(20,8) NOT NULL,
    trade_count integer NOT NULL,
    created_at timestamp with time zone DEFAULT now()
)
;;
CREATE TABLE market_data.derivatives_metrics (
    exchange character varying(16) NOT NULL,
    symbol character varying(32) NOT NULL,
    ts timestamp with time zone NOT NULL,
    oi_base numeric(28,8),
    oi_usd numeric(28,8),
    toptrader_ls_account numeric(18,8),
    toptrader_ls_position numeric(18,8),
    global_ls_account numeric(18,8),
    taker_ls_vol_ratio numeric(18,8),
    circulating_supply numeric(28,8)
)
;;
CREATE TABLE market_data.kline_taker_flow (
    exchange character varying(16) NOT NULL,
    symbol character varying(32) NOT NULL,
    "interval" character varying(8) NOT NULL,
    open_time timestamp with time zone NOT NULL,
    taker_buy_base numeric(28,8),
    taker_buy_quote numeric(28,8)
)
;;
CREATE TABLE market_data.liquidations (
    id bigint NOT NULL,
    exchange character varying(16) NOT NULL,
    symbol character varying(32) NOT NULL,
    ts timestamp with time zone NOT NULL,
    liquidated_position character varying(5) NOT NULL,
    price numeric(20,8) NOT NULL,
    qty numeric(28,8) NOT NULL,
    quote_qty numeric(28,8) GENERATED ALWAYS AS ((price * qty)) STORED,
    CONSTRAINT ck_liquidations_position CHECK (((liquidated_position)::text = ANY ((ARRAY['long'::character varying, 'short'::character varying])::text[])))
)
;;
CREATE TABLE market_data.squeeze_scores (
    ts timestamp with time zone NOT NULL,
    exchange character varying(16) NOT NULL,
    symbol character varying(32) NOT NULL,
    direction character varying(5) NOT NULL,
    score numeric(6,4) NOT NULL,
    band character varying(16) NOT NULL,
    p_squeeze_24h numeric(6,5),
    p_squeeze_72h numeric(6,5),
    model_version character varying(32),
    calibrated boolean DEFAULT false NOT NULL,
    evidence jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT ck_squeeze_scores_direction CHECK (((direction)::text = ANY ((ARRAY['short'::character varying, 'long'::character varying])::text[]))),
    CONSTRAINT ck_squeeze_scores_score CHECK (((score >= (0)::numeric) AND (score <= (1)::numeric)))
)
;;
CREATE TABLE audit.events (
    id bigint NOT NULL,
    event_id character varying(64) NOT NULL,
    event_type character varying(128) NOT NULL,
    source character varying(64) NOT NULL,
    environment character varying(16) NOT NULL,
    trace_id character varying(64),
    payload jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    actor character varying(256),
    action character varying(256) DEFAULT 'unknown'::character varying NOT NULL,
    target character varying(256),
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL
)
;;
CREATE SEQUENCE audit.events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
;;
ALTER SEQUENCE audit.events_id_seq OWNED BY audit.events.id
;;
CREATE TABLE backtest.backtest_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    idempotency_key text NOT NULL,
    strategy_id character varying(128),
    strategy_family character varying(64) NOT NULL,
    strategy_version character varying(32),
    config_source character varying(24) DEFAULT 'baseline'::character varying NOT NULL,
    config_snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    overrides jsonb,
    is_research_override boolean DEFAULT false NOT NULL,
    symbol character varying(32) NOT NULL,
    exchange character varying(32) DEFAULT 'binance'::character varying NOT NULL,
    market_type character varying(8) DEFAULT 'perp'::character varying NOT NULL,
    "interval" character varying(8) NOT NULL,
    start_ts timestamp with time zone NOT NULL,
    end_ts timestamp with time zone NOT NULL,
    initial_capital numeric(20,2) DEFAULT 100000 NOT NULL,
    slippage_bps numeric(8,3) DEFAULT 5 NOT NULL,
    fee_rate_bps numeric(8,3) DEFAULT 10 NOT NULL,
    leverage numeric(6,2) DEFAULT 1 NOT NULL,
    execution_model character varying(32) DEFAULT 'fill_simulator'::character varying NOT NULL,
    code_git_sha character varying(64),
    engine_version character varying(32),
    model_dependencies jsonb DEFAULT '{}'::jsonb NOT NULL,
    coverage_first timestamp with time zone,
    coverage_last timestamp with time zone,
    coverage_gap_summary jsonb DEFAULT '[]'::jsonb NOT NULL,
    data_policy character varying(24) DEFAULT 'available_only'::character varying NOT NULL,
    status character varying(16) DEFAULT 'queued'::character varying NOT NULL,
    progress_pct numeric(5,2) DEFAULT 0 NOT NULL,
    error text,
    requested_by character varying(128) DEFAULT 'operator'::character varying NOT NULL,
    correlation_id character varying(64),
    lease_expires_at timestamp with time zone,
    result_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    finished_at timestamp with time zone,
    CONSTRAINT ck_bt_job_config_source CHECK (((config_source)::text = ANY ((ARRAY['baseline'::character varying, 'saved_version'::character varying, 'override'::character varying])::text[]))),
    CONSTRAINT ck_bt_job_data_policy CHECK (((data_policy)::text = ANY ((ARRAY['available_only'::character varying, 'backfilled_first'::character varying])::text[]))),
    CONSTRAINT ck_bt_job_market_type CHECK (((market_type)::text = ANY ((ARRAY['perp'::character varying, 'spot'::character varying])::text[]))),
    CONSTRAINT ck_bt_job_status CHECK (((status)::text = ANY ((ARRAY['queued'::character varying, 'running'::character varying, 'completed'::character varying, 'failed'::character varying, 'cancelled'::character varying])::text[])))
)
;;
CREATE TABLE backtest.backtest_results (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    job_id uuid NOT NULL,
    total_trades integer DEFAULT 0 NOT NULL,
    net_pnl numeric(20,8) DEFAULT 0 NOT NULL,
    return_pct numeric(12,6),
    sharpe_ratio numeric(12,6),
    sortino_ratio numeric(12,6),
    max_drawdown_pct numeric(12,6),
    win_rate numeric(8,6),
    profit_factor numeric(12,6),
    avg_trade numeric(20,8),
    fees_paid numeric(20,8) DEFAULT 0 NOT NULL,
    slippage_paid numeric(20,8) DEFAULT 0 NOT NULL,
    long_count integer DEFAULT 0 NOT NULL,
    short_count integer DEFAULT 0 NOT NULL,
    long_pnl numeric(20,8) DEFAULT 0 NOT NULL,
    short_pnl numeric(20,8) DEFAULT 0 NOT NULL,
    final_equity numeric(20,8) DEFAULT 0 NOT NULL,
    equity_curve jsonb DEFAULT '[]'::jsonb NOT NULL,
    drawdown_curve jsonb DEFAULT '[]'::jsonb NOT NULL,
    per_regime jsonb,
    warnings jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE backtest.backtest_trades (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    result_id uuid NOT NULL,
    seq integer NOT NULL,
    direction character varying(10) NOT NULL,
    entry_at timestamp with time zone NOT NULL,
    entry_price numeric(20,8) NOT NULL,
    exit_at timestamp with time zone,
    exit_price numeric(20,8),
    quantity numeric(20,8) NOT NULL,
    pnl numeric(20,8) DEFAULT 0 NOT NULL,
    fee numeric(20,8) DEFAULT 0 NOT NULL,
    slippage_bps numeric(8,3) DEFAULT 0 NOT NULL,
    exit_reason character varying(24)
)
;;
CREATE TABLE evaluation.equity_curves (
    id bigint NOT NULL,
    report_id uuid NOT NULL,
    "timestamp" timestamp with time zone NOT NULL,
    equity numeric(20,8) NOT NULL,
    drawdown_pct double precision DEFAULT '0'::double precision NOT NULL,
    position_count integer DEFAULT 0 NOT NULL
)
;;
CREATE SEQUENCE evaluation.equity_curves_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
;;
ALTER SEQUENCE evaluation.equity_curves_id_seq OWNED BY evaluation.equity_curves.id
;;
CREATE TABLE evaluation.evaluation_reports (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    strategy_id character varying(128) NOT NULL,
    candidate_id uuid,
    environment character varying(20) NOT NULL,
    evaluation_type character varying(32) NOT NULL,
    period_start timestamp with time zone NOT NULL,
    period_end timestamp with time zone NOT NULL,
    total_trades integer DEFAULT 0 NOT NULL,
    winning_trades integer DEFAULT 0 NOT NULL,
    losing_trades integer DEFAULT 0 NOT NULL,
    win_rate double precision DEFAULT '0'::double precision NOT NULL,
    total_pnl numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    total_fees numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    net_pnl numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    sharpe_ratio double precision,
    sortino_ratio double precision,
    calmar_ratio double precision,
    max_drawdown_pct double precision DEFAULT '0'::double precision NOT NULL,
    max_drawdown_duration_hours double precision,
    profit_factor double precision,
    expectancy double precision,
    avg_win numeric(20,8),
    avg_loss numeric(20,8),
    avg_slippage_bps double precision,
    total_slippage_cost numeric(20,8),
    avg_latency_ms double precision,
    capital_utilization_pct double precision,
    return_on_capital double precision,
    max_exposure numeric(20,8),
    rolling_sharpe_std double precision,
    pnl_autocorrelation double precision,
    regime_performance jsonb DEFAULT '{}'::jsonb NOT NULL,
    extended_metrics jsonb DEFAULT '{}'::jsonb NOT NULL,
    drift_flags jsonb DEFAULT '[]'::jsonb NOT NULL,
    is_degraded boolean DEFAULT false NOT NULL,
    degradation_reason character varying(500),
    evaluated_at timestamp with time zone DEFAULT now() NOT NULL,
    psr double precision,
    dsr double precision,
    CONSTRAINT ck_evaluation_reports_env_type_coherence CHECK (((NOT (((environment)::text = 'live'::text) AND ((evaluation_type)::text = 'backtest'::text))) OR ((extended_metrics ? 'manual_entry'::text) AND (((extended_metrics ->> 'manual_entry'::text))::boolean = true))))
)
;;
CREATE TABLE evaluation.portfolio_evaluations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    environment character varying(20) NOT NULL,
    period_start timestamp with time zone NOT NULL,
    period_end timestamp with time zone NOT NULL,
    portfolio_sharpe double precision,
    portfolio_max_drawdown_pct double precision,
    portfolio_return_pct double precision,
    gross_exposure_avg double precision,
    net_exposure_avg double precision,
    concentration_hhi_avg double precision,
    diversification_ratio double precision,
    allocation_efficiency double precision,
    hedge_cost_total numeric(20,8),
    hedge_effectiveness double precision,
    strategy_attribution jsonb DEFAULT '{}'::jsonb NOT NULL,
    asset_attribution jsonb DEFAULT '{}'::jsonb NOT NULL,
    regime_attribution jsonb DEFAULT '{}'::jsonb NOT NULL,
    evaluated_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE evaluation.strategy_evaluations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    strategy_id character varying(128) NOT NULL,
    environment character varying(16) NOT NULL,
    period_start timestamp with time zone NOT NULL,
    period_end timestamp with time zone NOT NULL,
    total_trades integer,
    win_rate double precision,
    sharpe_ratio double precision,
    max_drawdown double precision,
    profit_factor double precision,
    total_pnl numeric(20,8),
    metrics jsonb DEFAULT '{}'::jsonb,
    evaluated_at timestamp with time zone DEFAULT now()
)
;;
CREATE TABLE market_data.candle_backfill_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    idempotency_key text NOT NULL,
    exchange character varying(32) NOT NULL,
    symbol character varying(32) NOT NULL,
    binance_symbol character varying(32) NOT NULL,
    "interval" character varying(8) NOT NULL,
    requested_interval character varying(8) NOT NULL,
    market_type character varying(8) DEFAULT 'perp'::character varying NOT NULL,
    mode character varying(24) NOT NULL,
    requested_start timestamp with time zone NOT NULL,
    requested_end timestamp with time zone NOT NULL,
    status character varying(16) DEFAULT 'queued'::character varying NOT NULL,
    progress_pct numeric(5,2) DEFAULT 0 NOT NULL,
    cursor_open_time timestamp with time zone,
    expected_candles bigint DEFAULT 0 NOT NULL,
    candles_fetched bigint DEFAULT 0 NOT NULL,
    candles_inserted bigint DEFAULT 0 NOT NULL,
    candles_skipped bigint DEFAULT 0 NOT NULL,
    gaps_remaining jsonb DEFAULT '[]'::jsonb NOT NULL,
    error text,
    last_error_at timestamp with time zone,
    requested_by character varying(128) DEFAULT 'operator'::character varying NOT NULL,
    correlation_id character varying(64),
    lease_expires_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    finished_at timestamp with time zone,
    CONSTRAINT ck_backfill_market_type CHECK (((market_type)::text = ANY ((ARRAY['perp'::character varying, 'spot'::character varying])::text[]))),
    CONSTRAINT ck_backfill_mode CHECK (((mode)::text = ANY ((ARRAY['requested_range'::character varying, 'missing_only'::character varying, 'custom'::character varying, 'max_history'::character varying])::text[]))),
    CONSTRAINT ck_backfill_status CHECK (((status)::text = ANY ((ARRAY['queued'::character varying, 'running'::character varying, 'paused'::character varying, 'completed'::character varying, 'partial'::character varying, 'failed'::character varying, 'cancelled'::character varying])::text[])))
)
;;
CREATE SEQUENCE market_data.candles_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
;;
ALTER SEQUENCE market_data.candles_id_seq OWNED BY market_data.candles.id
;;
CREATE TABLE market_data.exchange_health (
    id bigint NOT NULL,
    exchange character varying(32) NOT NULL,
    status character varying(16) NOT NULL,
    latency_ms integer,
    error_rate_1m double precision,
    checked_at timestamp with time zone DEFAULT now()
)
;;
CREATE SEQUENCE market_data.exchange_health_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
;;
ALTER SEQUENCE market_data.exchange_health_id_seq OWNED BY market_data.exchange_health.id
;;
CREATE TABLE market_data.funding_rates (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    exchange character varying(32) DEFAULT 'binance'::character varying NOT NULL,
    symbol character varying(32) NOT NULL,
    funding_time timestamp with time zone NOT NULL,
    funding_rate numeric(20,10) NOT NULL,
    mark_price numeric(20,8),
    index_price numeric(20,8),
    created_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE market_data.hydrator_state (
    job character varying(64) NOT NULL,
    last_full_refresh_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE market_data.instruments (
    id bigint NOT NULL,
    exchange character varying(32) NOT NULL,
    symbol character varying(32) NOT NULL,
    asset_class character varying(16) NOT NULL,
    currency character varying(8) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    first_available_at timestamp with time zone,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_instruments_asset_class CHECK (((asset_class)::text = ANY ((ARRAY['crypto_perp'::character varying, 'crypto_spot'::character varying, 'us_equity'::character varying])::text[])))
)
;;
CREATE SEQUENCE market_data.instruments_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
;;
ALTER SEQUENCE market_data.instruments_id_seq OWNED BY market_data.instruments.id
;;
CREATE SEQUENCE market_data.liquidations_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
;;
ALTER SEQUENCE market_data.liquidations_id_seq OWNED BY market_data.liquidations.id
;;
CREATE TABLE market_data.market_regime (
    market character varying(8) NOT NULL,
    as_of date NOT NULL,
    index_symbol character varying(16),
    index_close numeric(20,6),
    index_ma_200 numeric(20,6),
    index_above_ma_pct numeric(14,6),
    index_return_12m numeric(14,6),
    trend character varying(8),
    breadth_above_200d numeric(14,6),
    breadth_measured integer,
    earnings_yield_weighted numeric(14,6),
    earnings_yield_median numeric(14,6),
    valuation_measured integer,
    risk_free_rate numeric(14,6),
    risk_free_source text,
    equity_risk_premium numeric(14,6),
    inflation_rate numeric(14,6),
    real_risk_free_rate numeric(14,6),
    risk_budget numeric(6,4) NOT NULL,
    risk_budget_reason text,
    computed_at timestamp with time zone NOT NULL
)
;;
CREATE TABLE market_data.squeeze_outcomes (
    ts timestamp with time zone NOT NULL,
    exchange character varying(16) NOT NULL,
    symbol character varying(32) NOT NULL,
    direction character varying(5) NOT NULL,
    horizon_hours integer NOT NULL,
    realized boolean NOT NULL,
    probability numeric(6,5),
    brier numeric(8,6),
    max_move_pct numeric(10,4),
    oi_drop_pct numeric(10,4),
    labeled_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_squeeze_outcomes_direction CHECK (((direction)::text = ANY ((ARRAY['short'::character varying, 'long'::character varying])::text[])))
)
;;
CREATE TABLE market_data.watchlist_entries (
    entry_id uuid DEFAULT gen_random_uuid() NOT NULL,
    owner character varying(64) DEFAULT 'operator'::character varying NOT NULL,
    symbol character varying(32) NOT NULL,
    exchange character varying(32) DEFAULT 'binance'::character varying NOT NULL,
    added_at timestamp with time zone NOT NULL,
    entry_price numeric(20,8) NOT NULL,
    entry_price_source character varying(24) DEFAULT 'candle_close'::character varying NOT NULL,
    last_price numeric(20,8) NOT NULL,
    last_price_at timestamp with time zone NOT NULL,
    last_candle_open_time timestamp with time zone NOT NULL,
    highest_price_since_added numeric(20,8) NOT NULL,
    lowest_price_since_added numeric(20,8) NOT NULL,
    current_change_pct double precision DEFAULT 0 NOT NULL,
    max_gain_pct double precision DEFAULT 0 NOT NULL,
    max_drawdown_pct double precision DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    note text,
    CONSTRAINT ck_watchlist_entry_price_positive CHECK ((entry_price > (0)::numeric))
)
;;
CREATE TABLE narrative.dashboard_snapshots (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    view_key character varying(64) NOT NULL,
    generated_at timestamp with time zone NOT NULL,
    payload jsonb NOT NULL
)
;;
CREATE TABLE narrative.observations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    source character varying(64) NOT NULL,
    entity_type character varying(32) NOT NULL,
    entity_id character varying(128) NOT NULL,
    metric character varying(64) NOT NULL,
    value double precision NOT NULL,
    observed_at timestamp with time zone NOT NULL,
    ingested_at timestamp with time zone NOT NULL,
    meta jsonb DEFAULT '{}'::jsonb NOT NULL
)
;;
CREATE TABLE news.ai_analyses (
    analysis_id uuid DEFAULT gen_random_uuid() NOT NULL,
    article_id uuid NOT NULL,
    status character varying(16) DEFAULT 'queued'::character varying NOT NULL,
    requested_by character varying(64) DEFAULT 'operator'::character varying NOT NULL,
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    model_id character varying(64) DEFAULT ''::character varying NOT NULL,
    prompt_version character varying(32) DEFAULT ''::character varying NOT NULL,
    result jsonb,
    error text DEFAULT ''::text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    backend character varying(24)
)
;;
CREATE TABLE news.analysis_outcomes (
    analysis_id uuid NOT NULL,
    asset character varying(16) NOT NULL,
    symbol character varying(32),
    direction character varying(24) NOT NULL,
    confidence double precision NOT NULL,
    impact_horizon character varying(16) NOT NULL,
    anchored_at timestamp with time zone NOT NULL,
    horizon_end timestamp with time zone NOT NULL,
    price_start double precision,
    price_end double precision,
    realized_return double precision,
    direction_hit boolean,
    brier double precision,
    scoreable boolean NOT NULL,
    unscoreable_reason character varying(32) DEFAULT ''::character varying NOT NULL,
    operator_verdict character varying(16),
    labeled_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE news.article_assets (
    article_id uuid NOT NULL,
    asset character varying(16) NOT NULL,
    symbol character varying(32),
    relevance character varying(16) NOT NULL,
    match_source character varying(24) NOT NULL,
    matched_alias character varying(64) DEFAULT ''::character varying NOT NULL,
    confidence double precision DEFAULT 1.0 NOT NULL
)
;;
CREATE TABLE news.articles (
    article_id uuid DEFAULT gen_random_uuid() NOT NULL,
    dedup_key character varying(64) NOT NULL,
    canonical_url text NOT NULL,
    title text NOT NULL,
    publisher character varying(128) DEFAULT ''::character varying NOT NULL,
    source character varying(32) NOT NULL,
    source_url text DEFAULT ''::text NOT NULL,
    raw_tags jsonb DEFAULT '[]'::jsonb NOT NULL,
    published_at timestamp with time zone NOT NULL,
    published_at_precision character varying(8) DEFAULT 'minute'::character varying NOT NULL,
    body text DEFAULT ''::text NOT NULL,
    content_status character varying(24) DEFAULT 'pending'::character varying NOT NULL,
    content_error text DEFAULT ''::text NOT NULL,
    content_fetched_at timestamp with time zone,
    ingested_at timestamp with time zone DEFAULT now() NOT NULL,
    cluster_id uuid
)
;;
CREATE TABLE news.feedback (
    feedback_id uuid DEFAULT gen_random_uuid() NOT NULL,
    article_id uuid NOT NULL,
    target character varying(16) NOT NULL,
    asset character varying(16),
    analysis_id uuid,
    verdict character varying(16) NOT NULL,
    note text DEFAULT ''::text NOT NULL,
    submitted_by character varying(64) DEFAULT 'operator'::character varying NOT NULL,
    submitted_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_news_feedback_shape CHECK (((((target)::text = 'mapping'::text) AND (asset IS NOT NULL) AND (analysis_id IS NULL)) OR (((target)::text = 'analysis'::text) AND (analysis_id IS NOT NULL) AND (asset IS NULL))))
)
;;
CREATE TABLE portfolio.allocation_state (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    environment character varying(20) NOT NULL,
    strategy_id character varying(128) NOT NULL,
    allocated_weight double precision DEFAULT '0'::double precision NOT NULL,
    current_weight double precision DEFAULT '0'::double precision NOT NULL,
    max_weight double precision DEFAULT '0.1'::double precision NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE portfolio.balances (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    environment character varying(20) NOT NULL,
    total_equity numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    available_balance numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    margin_used numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    unrealized_pnl numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    realized_pnl_today numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    peak_equity numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE portfolio.event_outbox (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    subject character varying(256) NOT NULL,
    event_type character varying(128) NOT NULL,
    aggregate_id character varying(128),
    envelope jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    attempt_count integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone DEFAULT now() NOT NULL,
    last_attempt_at timestamp with time zone,
    last_error text,
    published_at timestamp with time zone,
    CONSTRAINT ck_portfolio_event_outbox_attempt_count CHECK ((attempt_count >= 0)),
    CONSTRAINT ck_portfolio_event_outbox_status CHECK (((status)::text = ANY (ARRAY[('pending'::character varying)::text, ('published'::character varying)::text, ('poison'::character varying)::text])))
)
;;
CREATE TABLE portfolio.position_checkpoints (
    environment character varying(20) NOT NULL,
    symbol character varying(32) NOT NULL,
    strategy_id character varying(128) NOT NULL,
    as_of timestamp with time zone NOT NULL,
    side character varying(10) NOT NULL,
    quantity numeric(20,8) DEFAULT 0 NOT NULL,
    avg_entry_price numeric(20,8) DEFAULT 0 NOT NULL,
    realized_pnl numeric(20,8) DEFAULT 0 NOT NULL,
    source character varying(16) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    venue character varying(64) DEFAULT 'binance-global-perp'::character varying NOT NULL
)
;;
CREATE TABLE portfolio.positions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    environment character varying(20) NOT NULL,
    symbol character varying(32) NOT NULL,
    strategy_id character varying(128) NOT NULL,
    side character varying(10) DEFAULT 'flat'::character varying NOT NULL,
    quantity numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    avg_entry_price numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    current_price numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    unrealized_pnl numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    realized_pnl numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    position_type character varying(32) DEFAULT 'directional'::character varying NOT NULL,
    opened_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    barrier_state jsonb,
    trailing_stop_state jsonb,
    leverage_used numeric(5,2),
    exit_method character varying(64),
    venue character varying(64) DEFAULT 'binance-global-perp'::character varying NOT NULL
)
;;
CREATE TABLE portfolio.snapshots (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    environment character varying(20) NOT NULL,
    total_equity numeric(20,8) NOT NULL,
    available_balance numeric(20,8) NOT NULL,
    unrealized_pnl numeric(20,8) NOT NULL,
    gross_exposure numeric(20,8) NOT NULL,
    net_exposure numeric(20,8) NOT NULL,
    concentration_hhi double precision DEFAULT '0'::double precision NOT NULL,
    active_positions integer DEFAULT 0 NOT NULL,
    active_strategies integer DEFAULT 0 NOT NULL,
    snapshot_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE research.control (
    id smallint DEFAULT 1 NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    model character varying(64) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    backend character varying(24),
    CONSTRAINT control_id_check CHECK ((id = 1))
)
;;
CREATE TABLE research.llm_calls (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    signal_id character varying(64),
    tag character varying(16) NOT NULL,
    model_id character varying(64) NOT NULL,
    prompt_version character varying(32) NOT NULL,
    source_hashes jsonb DEFAULT '[]'::jsonb NOT NULL,
    request text DEFAULT ''::text NOT NULL,
    response jsonb DEFAULT '{}'::jsonb NOT NULL,
    input_tokens integer DEFAULT 0 NOT NULL,
    output_tokens integer DEFAULT 0 NOT NULL,
    cost_usd double precision DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE research.outcomes (
    signal_id character varying(64) NOT NULL,
    horizon_end timestamp with time zone NOT NULL,
    adverse boolean,
    realized_return double precision,
    brier double precision,
    labeled_at timestamp with time zone DEFAULT now() NOT NULL,
    scoreable boolean DEFAULT true NOT NULL
)
;;
CREATE TABLE research.signals (
    signal_id character varying(64) NOT NULL,
    dedup_key character varying(128) NOT NULL,
    event_type character varying(32) NOT NULL,
    symbols jsonb DEFAULT '[]'::jsonb NOT NULL,
    direction character varying(16) NOT NULL,
    risk_flags jsonb DEFAULT '[]'::jsonb NOT NULL,
    sentiment_score double precision NOT NULL,
    confidence double precision NOT NULL,
    horizon character varying(16) NOT NULL,
    summary text DEFAULT ''::text NOT NULL,
    evidence_urls jsonb DEFAULT '[]'::jsonb NOT NULL,
    source character varying(64) NOT NULL,
    source_hashes jsonb DEFAULT '[]'::jsonb NOT NULL,
    model_id character varying(64) NOT NULL,
    prompt_version character varying(32) NOT NULL,
    environment character varying(20) DEFAULT 'shadow'::character varying NOT NULL,
    observed_at timestamp with time zone NOT NULL,
    as_of timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE strategies.candidate_artifacts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    candidate_id uuid NOT NULL,
    artifact_type character varying(32) NOT NULL,
    evaluation_report_id uuid,
    backtest_run_id uuid,
    walk_forward_run_id uuid,
    summary jsonb DEFAULT '{}'::jsonb NOT NULL,
    passed_gate boolean DEFAULT false NOT NULL,
    gate_criteria jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE strategies.event_outbox (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    subject character varying(256) NOT NULL,
    event_type character varying(128) NOT NULL,
    aggregate_id character varying(128),
    envelope jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    attempt_count integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone DEFAULT now() NOT NULL,
    last_attempt_at timestamp with time zone,
    last_error text,
    published_at timestamp with time zone,
    CONSTRAINT ck_strategies_event_outbox_attempt_count CHECK ((attempt_count >= 0)),
    CONSTRAINT ck_strategies_event_outbox_status CHECK (((status)::text = ANY (ARRAY[('pending'::character varying)::text, ('published'::character varying)::text, ('poison'::character varying)::text])))
)
;;
CREATE TABLE strategies.promotion_candidate_artifacts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    candidate_id character varying(64) NOT NULL,
    sequence integer NOT NULL,
    artifact_id character varying(64) NOT NULL,
    artifact_type character varying(32) NOT NULL,
    stage character varying(32) NOT NULL,
    evaluation_report jsonb DEFAULT '{}'::jsonb NOT NULL,
    gate_results jsonb DEFAULT '[]'::jsonb NOT NULL,
    metadata_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at_iso character varying(40) DEFAULT ''::character varying NOT NULL,
    row_created_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE strategies.promotion_candidates (
    candidate_id character varying(64) NOT NULL,
    strategy_family character varying(128) NOT NULL,
    name character varying(256) NOT NULL,
    version character varying(32) NOT NULL,
    parameters jsonb DEFAULT '{}'::jsonb NOT NULL,
    parameter_bounds jsonb DEFAULT '{}'::jsonb NOT NULL,
    symbols jsonb DEFAULT '[]'::jsonb NOT NULL,
    lineage jsonb DEFAULT '{}'::jsonb NOT NULL,
    current_stage character varying(32) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    rejection_reason text,
    approved_by character varying(128),
    approved_at character varying(40),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE strategies.promotion_records (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    strategy_id character varying(128) NOT NULL,
    from_stage character varying(32) NOT NULL,
    to_stage character varying(32) NOT NULL,
    promoted_by character varying(128) NOT NULL,
    gate_checks jsonb DEFAULT '{}'::jsonb NOT NULL,
    evaluation_summary jsonb DEFAULT '{}'::jsonb NOT NULL,
    notes text,
    promoted_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE strategies.promotion_stages (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    strategy_id character varying(128) NOT NULL,
    from_stage character varying(32) NOT NULL,
    to_stage character varying(32) NOT NULL,
    promoted_by character varying(128) NOT NULL,
    gate_checks jsonb DEFAULT '[]'::jsonb NOT NULL,
    evaluation_summary jsonb DEFAULT '{}'::jsonb NOT NULL,
    gate_policy_version character varying(16),
    promoted_at timestamp with time zone DEFAULT now()
)
;;
CREATE TABLE strategies.strategies (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    strategy_id character varying(128) NOT NULL,
    name character varying(256) NOT NULL,
    family character varying(64) NOT NULL,
    version_major integer DEFAULT 1 NOT NULL,
    version_minor integer DEFAULT 0 NOT NULL,
    version_patch integer DEFAULT 0 NOT NULL,
    description text,
    parameters jsonb DEFAULT '{}'::jsonb NOT NULL,
    symbols jsonb DEFAULT '[]'::jsonb NOT NULL,
    current_stage character varying(32) DEFAULT '''proposed'''::character varying NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    parameter_bounds jsonb DEFAULT '{}'::jsonb NOT NULL,
    intervals jsonb DEFAULT '[]'::jsonb NOT NULL,
    regime_compatibility jsonb DEFAULT '[]'::jsonb NOT NULL,
    max_allocation_pct double precision DEFAULT '10'::double precision NOT NULL,
    created_by character varying(128) DEFAULT 'operator'::character varying NOT NULL,
    watchdog_pnl_anchor numeric(20,8) DEFAULT 0 NOT NULL,
    deactivation_reason character varying(64),
    CONSTRAINT ck_strategies_deactivation_reason CHECK (((deactivation_reason IS NULL) OR ((deactivation_reason)::text = ANY (ARRAY[('is_degraded'::character varying)::text, ('drawdown'::character varying)::text, ('max_holding_bars'::character varying)::text, ('barrier_breach'::character varying)::text, ('regime_lock'::character varying)::text, ('auto_retire_drift'::character varying)::text, ('mainnet_validation_failed'::character varying)::text, ('manual'::character varying)::text, ('replaced_by_mutant'::character varying)::text]))))
)
;;
CREATE TABLE strategies.strategy_candidates (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    parent_strategy_id character varying(128),
    candidate_strategy_id character varying(128) NOT NULL,
    name character varying(256) NOT NULL,
    family character varying(64) NOT NULL,
    version_major integer NOT NULL,
    version_minor integer NOT NULL,
    version_patch integer NOT NULL,
    description text,
    parameters jsonb NOT NULL,
    parameter_bounds jsonb DEFAULT '{}'::jsonb NOT NULL,
    symbols jsonb NOT NULL,
    intervals jsonb DEFAULT '[]'::jsonb NOT NULL,
    regime_compatibility jsonb DEFAULT '[]'::jsonb NOT NULL,
    stage character varying(32) DEFAULT '''draft'''::character varying NOT NULL,
    proposed_by character varying(128) NOT NULL,
    proposal_rationale text,
    change_summary text,
    lineage jsonb DEFAULT '[]'::jsonb NOT NULL,
    experiment_tags jsonb DEFAULT '[]'::jsonb NOT NULL,
    approved_by character varying(128),
    approved_at timestamp with time zone,
    rejection_reason text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE strategies.strategy_family_defaults (
    family character varying(64) NOT NULL,
    exit_method character varying(64) NOT NULL,
    trail_atr_mult numeric(6,3),
    leverage_class_mod numeric(4,2) DEFAULT 1.0 NOT NULL,
    time_stop_bars integer DEFAULT 24 NOT NULL,
    notes text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE trading.idempotency_keys (
    key character varying(128) NOT NULL,
    result jsonb,
    created_at timestamp with time zone DEFAULT now(),
    expires_at timestamp with time zone NOT NULL
)
;;
CREATE TABLE trading.orders (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    internal_order_id character varying(64) NOT NULL,
    exchange_order_id character varying(128),
    trace_id character varying(64) NOT NULL,
    environment character varying(16) NOT NULL,
    symbol character varying(32) NOT NULL,
    side character varying(8) NOT NULL,
    order_type character varying(16) NOT NULL,
    quantity numeric(20,8) NOT NULL,
    price numeric(20,8),
    filled_quantity numeric(20,8) DEFAULT '0'::numeric,
    avg_fill_price numeric(20,8),
    fee numeric(20,8) DEFAULT '0'::numeric,
    status character varying(16) DEFAULT '''pending'''::character varying NOT NULL,
    strategy_id character varying(128) NOT NULL,
    slippage_bps numeric(10,4),
    latency_ms integer,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now()
)
;;
CREATE TABLE trading.paper_balances (
    id character varying(36) NOT NULL,
    environment character varying(20) DEFAULT 'paper'::character varying NOT NULL,
    total_equity numeric(20,8) DEFAULT 100000.00000000 NOT NULL,
    available_balance numeric(20,8) DEFAULT 100000.00000000 NOT NULL,
    margin_used numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    unrealized_pnl numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    realized_pnl_today numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    peak_equity numeric(20,8) DEFAULT 100000.00000000 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE trading.paper_event_outbox (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    subject character varying(256) NOT NULL,
    event_type character varying(128) NOT NULL,
    aggregate_id character varying(128),
    envelope jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    attempt_count integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone DEFAULT now() NOT NULL,
    last_attempt_at timestamp with time zone,
    last_error text,
    published_at timestamp with time zone,
    CONSTRAINT ck_trading_paper_event_outbox_attempt_count CHECK ((attempt_count >= 0)),
    CONSTRAINT ck_trading_paper_event_outbox_status CHECK (((status)::text = ANY (ARRAY[('pending'::character varying)::text, ('published'::character varying)::text, ('poison'::character varying)::text])))
)
;;
CREATE TABLE trading.paper_funding_settlements (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    funding_event_id uuid NOT NULL,
    strategy_id character varying(64) NOT NULL,
    symbol character varying(32) NOT NULL,
    side character varying(10) NOT NULL,
    quantity numeric(20,8) NOT NULL,
    funding_rate numeric(20,10) NOT NULL,
    mark_price numeric(20,8) NOT NULL,
    settlement_amount numeric(20,8) NOT NULL,
    settled_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE trading.paper_orders (
    id character varying(36) NOT NULL,
    order_id character varying(64) NOT NULL,
    intent_id character varying(64) NOT NULL,
    symbol character varying(32) NOT NULL,
    side character varying(10) NOT NULL,
    order_type character varying(20) NOT NULL,
    quantity numeric(20,8) NOT NULL,
    price numeric(20,8),
    filled_quantity numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    avg_fill_price numeric(20,8),
    fee numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    slippage_bps numeric(10,4),
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    strategy_id character varying(64) NOT NULL,
    latency_ms integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    venue character varying(64) DEFAULT 'binance-global-perp'::character varying NOT NULL
)
;;
CREATE TABLE trading.paper_positions (
    id character varying(36) NOT NULL,
    symbol character varying(32) NOT NULL,
    strategy_id character varying(64) NOT NULL,
    side character varying(10) DEFAULT 'flat'::character varying NOT NULL,
    quantity numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    avg_entry_price numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    current_price numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    unrealized_pnl numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    realized_pnl numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    position_type character varying(20) DEFAULT 'directional'::character varying NOT NULL,
    opened_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    venue character varying(64) DEFAULT 'binance-global-perp'::character varying NOT NULL
)
;;
CREATE TABLE trading.portfolio_snapshots (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    environment character varying(16) NOT NULL,
    total_equity numeric(20,8) NOT NULL,
    available_balance numeric(20,8) NOT NULL,
    unrealized_pnl numeric(20,8),
    daily_pnl numeric(20,8),
    drawdown_from_peak numeric(10,6),
    active_positions integer DEFAULT 0,
    gross_exposure numeric(20,8),
    net_exposure numeric(20,8),
    concentration_hhi double precision,
    snapshot_at timestamp with time zone DEFAULT now()
)
;;
CREATE TABLE trading.positions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    environment character varying(16) NOT NULL,
    symbol character varying(32) NOT NULL,
    strategy_id character varying(128) NOT NULL,
    side character varying(8) NOT NULL,
    quantity numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    avg_entry_price numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    current_price numeric(20,8),
    unrealized_pnl numeric(20,8) DEFAULT '0'::numeric,
    realized_pnl numeric(20,8) DEFAULT '0'::numeric,
    position_type character varying(16) DEFAULT '''directional'''::character varying NOT NULL,
    trade_group_id uuid,
    hedges_position_id uuid,
    pair_id character varying(128),
    opened_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now()
)
;;
CREATE TABLE trading.risk_state (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    environment character varying(20) NOT NULL,
    daily_pnl numeric(18,8) DEFAULT '0'::numeric NOT NULL,
    daily_loss_count integer DEFAULT 0 NOT NULL,
    peak_equity numeric(18,8) DEFAULT '0'::numeric NOT NULL,
    current_drawdown_pct double precision DEFAULT '0'::double precision NOT NULL,
    open_position_count integer DEFAULT 0 NOT NULL,
    gross_exposure numeric(18,8) DEFAULT '0'::numeric NOT NULL,
    net_exposure numeric(18,8) DEFAULT '0'::numeric NOT NULL,
    kill_switch_active boolean DEFAULT false NOT NULL,
    kill_switch_reason character varying(500),
    kill_switch_activated_at timestamp with time zone,
    maintenance_mode boolean DEFAULT false NOT NULL,
    global_risk_multiplier double precision DEFAULT '1'::double precision NOT NULL,
    disabled_symbols jsonb DEFAULT '[]'::jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE trading.sandbox_equity_curves (
    id bigint NOT NULL,
    environment character varying(20) NOT NULL,
    strategy_id character varying(128),
    equity numeric(20,8) NOT NULL,
    drawdown_pct double precision DEFAULT '0'::double precision NOT NULL,
    unrealized_pnl numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    realized_pnl numeric(20,8) DEFAULT '0'::numeric NOT NULL,
    snapshot_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE SEQUENCE trading.sandbox_equity_curves_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
;;
ALTER SEQUENCE trading.sandbox_equity_curves_id_seq OWNED BY trading.sandbox_equity_curves.id
;;
CREATE TABLE trading.shadow_orders (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    strategy_id character varying(128) NOT NULL,
    symbol character varying(32) NOT NULL,
    side character varying(10) NOT NULL,
    order_type character varying(20) NOT NULL,
    quantity numeric(20,8) NOT NULL,
    intended_price numeric(20,8),
    simulated_fill_price numeric(20,8),
    actual_market_price numeric(20,8),
    simulated_pnl numeric(20,8),
    would_have_been_approved boolean,
    risk_verdict character varying(16),
    features_snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
)
;;
CREATE TABLE trading.trade_groups (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    group_type character varying(32) NOT NULL,
    status character varying(16) DEFAULT '''pending'''::character varying NOT NULL,
    strategy_id character varying(128),
    metadata jsonb DEFAULT '{}'::jsonb,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now()
)
;;
CREATE TABLE trading.trade_intents (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    trace_id character varying(64) NOT NULL,
    environment character varying(16) NOT NULL,
    symbol character varying(32) NOT NULL,
    direction character varying(16) NOT NULL,
    strategy_id character varying(128) NOT NULL,
    strategy_version character varying(16) NOT NULL,
    quantity numeric(20,8),
    notional_value numeric(20,8),
    risk_verdict character varying(16),
    risk_checks jsonb DEFAULT '[]'::jsonb,
    agent_decision jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now()
)
;;
ALTER TABLE ONLY audit.events ALTER COLUMN id SET DEFAULT nextval('audit.events_id_seq'::regclass)
;;
ALTER TABLE ONLY evaluation.equity_curves ALTER COLUMN id SET DEFAULT nextval('evaluation.equity_curves_id_seq'::regclass)
;;
ALTER TABLE ONLY market_data.candles ALTER COLUMN id SET DEFAULT nextval('market_data.candles_id_seq'::regclass)
;;
ALTER TABLE ONLY market_data.exchange_health ALTER COLUMN id SET DEFAULT nextval('market_data.exchange_health_id_seq'::regclass)
;;
ALTER TABLE ONLY market_data.instruments ALTER COLUMN id SET DEFAULT nextval('market_data.instruments_id_seq'::regclass)
;;
ALTER TABLE ONLY market_data.liquidations ALTER COLUMN id SET DEFAULT nextval('market_data.liquidations_id_seq'::regclass)
;;
ALTER TABLE ONLY trading.sandbox_equity_curves ALTER COLUMN id SET DEFAULT nextval('trading.sandbox_equity_curves_id_seq'::regclass)
;;
ALTER TABLE ONLY audit.events
    ADD CONSTRAINT events_event_id_key UNIQUE (event_id)
;;
ALTER TABLE ONLY audit.events
    ADD CONSTRAINT events_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY backtest.backtest_jobs
    ADD CONSTRAINT backtest_jobs_idempotency_key_key UNIQUE (idempotency_key)
;;
ALTER TABLE ONLY backtest.backtest_jobs
    ADD CONSTRAINT backtest_jobs_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY backtest.backtest_results
    ADD CONSTRAINT backtest_results_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY backtest.backtest_trades
    ADD CONSTRAINT backtest_trades_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY evaluation.equity_curves
    ADD CONSTRAINT equity_curves_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY evaluation.evaluation_reports
    ADD CONSTRAINT evaluation_reports_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY evaluation.portfolio_evaluations
    ADD CONSTRAINT portfolio_evaluations_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY evaluation.strategy_evaluations
    ADD CONSTRAINT strategy_evaluations_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY market_data.candle_backfill_jobs
    ADD CONSTRAINT candle_backfill_jobs_idempotency_key_key UNIQUE (idempotency_key)
;;
ALTER TABLE ONLY market_data.candle_backfill_jobs
    ADD CONSTRAINT candle_backfill_jobs_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY market_data.candles
    ADD CONSTRAINT candles_pkey PRIMARY KEY (id, open_time)
;;
ALTER TABLE ONLY market_data.derivatives_metrics
    ADD CONSTRAINT derivatives_metrics_pkey PRIMARY KEY (exchange, symbol, ts)
;;
ALTER TABLE ONLY market_data.exchange_health
    ADD CONSTRAINT exchange_health_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY market_data.funding_rates
    ADD CONSTRAINT funding_rates_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY market_data.hydrator_state
    ADD CONSTRAINT hydrator_state_pkey PRIMARY KEY (job)
;;
ALTER TABLE ONLY market_data.instruments
    ADD CONSTRAINT instruments_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY market_data.kline_taker_flow
    ADD CONSTRAINT kline_taker_flow_pkey PRIMARY KEY (exchange, symbol, "interval", open_time)
;;
ALTER TABLE ONLY market_data.liquidations
    ADD CONSTRAINT liquidations_pkey PRIMARY KEY (id, ts)
;;
ALTER TABLE ONLY market_data.market_regime
    ADD CONSTRAINT market_regime_pkey PRIMARY KEY (market, as_of)
;;
ALTER TABLE ONLY market_data.squeeze_outcomes
    ADD CONSTRAINT squeeze_outcomes_pkey PRIMARY KEY (exchange, symbol, direction, horizon_hours, ts)
;;
ALTER TABLE ONLY market_data.squeeze_scores
    ADD CONSTRAINT squeeze_scores_pkey PRIMARY KEY (exchange, symbol, direction, ts)
;;
ALTER TABLE ONLY market_data.candles
    ADD CONSTRAINT uq_candle UNIQUE (exchange, symbol, "interval", open_time)
;;
ALTER TABLE ONLY market_data.funding_rates
    ADD CONSTRAINT uq_funding_rates_exchange_symbol_time UNIQUE (exchange, symbol, funding_time)
;;
ALTER TABLE ONLY market_data.instruments
    ADD CONSTRAINT uq_instrument UNIQUE (exchange, symbol)
;;
ALTER TABLE ONLY market_data.watchlist_entries
    ADD CONSTRAINT uq_watchlist_owner_pair UNIQUE (owner, exchange, symbol)
;;
ALTER TABLE ONLY market_data.watchlist_entries
    ADD CONSTRAINT watchlist_entries_pkey PRIMARY KEY (entry_id)
;;
ALTER TABLE ONLY narrative.dashboard_snapshots
    ADD CONSTRAINT dashboard_snapshots_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY narrative.observations
    ADD CONSTRAINT observations_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY narrative.dashboard_snapshots
    ADD CONSTRAINT uq_narrative_dashboard_snapshots_view_time UNIQUE (view_key, generated_at)
;;
ALTER TABLE ONLY narrative.observations
    ADD CONSTRAINT uq_narrative_observations_natural_key UNIQUE (source, entity_type, entity_id, metric, observed_at)
;;
ALTER TABLE ONLY news.ai_analyses
    ADD CONSTRAINT ai_analyses_pkey PRIMARY KEY (analysis_id)
;;
ALTER TABLE ONLY news.analysis_outcomes
    ADD CONSTRAINT analysis_outcomes_pkey PRIMARY KEY (analysis_id, asset)
;;
ALTER TABLE ONLY news.article_assets
    ADD CONSTRAINT article_assets_pkey PRIMARY KEY (article_id, asset, relevance)
;;
ALTER TABLE ONLY news.articles
    ADD CONSTRAINT articles_dedup_key_key UNIQUE (dedup_key)
;;
ALTER TABLE ONLY news.articles
    ADD CONSTRAINT articles_pkey PRIMARY KEY (article_id)
;;
ALTER TABLE ONLY news.feedback
    ADD CONSTRAINT feedback_pkey PRIMARY KEY (feedback_id)
;;
ALTER TABLE ONLY portfolio.allocation_state
    ADD CONSTRAINT allocation_state_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY portfolio.balances
    ADD CONSTRAINT balances_environment_key UNIQUE (environment)
;;
ALTER TABLE ONLY portfolio.balances
    ADD CONSTRAINT balances_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY portfolio.event_outbox
    ADD CONSTRAINT event_outbox_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY portfolio.position_checkpoints
    ADD CONSTRAINT position_checkpoints_pkey PRIMARY KEY (environment, venue, symbol, strategy_id)
;;
ALTER TABLE ONLY portfolio.positions
    ADD CONSTRAINT positions_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY portfolio.snapshots
    ADD CONSTRAINT snapshots_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY portfolio.allocation_state
    ADD CONSTRAINT uq_allocation_env_strategy UNIQUE (environment, strategy_id)
;;
ALTER TABLE ONLY portfolio.positions
    ADD CONSTRAINT uq_portfolio_pos UNIQUE (environment, venue, symbol, strategy_id)
;;
ALTER TABLE ONLY research.control
    ADD CONSTRAINT control_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY research.llm_calls
    ADD CONSTRAINT llm_calls_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY research.outcomes
    ADD CONSTRAINT outcomes_pkey PRIMARY KEY (signal_id)
;;
ALTER TABLE ONLY research.signals
    ADD CONSTRAINT signals_dedup_key_key UNIQUE (dedup_key)
;;
ALTER TABLE ONLY research.signals
    ADD CONSTRAINT signals_pkey PRIMARY KEY (signal_id)
;;
ALTER TABLE ONLY strategies.candidate_artifacts
    ADD CONSTRAINT candidate_artifacts_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY strategies.event_outbox
    ADD CONSTRAINT event_outbox_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY strategies.promotion_candidate_artifacts
    ADD CONSTRAINT promotion_candidate_artifacts_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY strategies.promotion_candidates
    ADD CONSTRAINT promotion_candidates_pkey PRIMARY KEY (candidate_id)
;;
ALTER TABLE ONLY strategies.promotion_records
    ADD CONSTRAINT promotion_records_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY strategies.promotion_stages
    ADD CONSTRAINT promotion_stages_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY strategies.strategies
    ADD CONSTRAINT strategies_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY strategies.strategies
    ADD CONSTRAINT strategies_strategy_id_key UNIQUE (strategy_id)
;;
ALTER TABLE ONLY strategies.strategy_candidates
    ADD CONSTRAINT strategy_candidates_candidate_strategy_id_key UNIQUE (candidate_strategy_id)
;;
ALTER TABLE ONLY strategies.strategy_candidates
    ADD CONSTRAINT strategy_candidates_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY strategies.strategy_family_defaults
    ADD CONSTRAINT strategy_family_defaults_pkey PRIMARY KEY (family)
;;
ALTER TABLE ONLY strategies.promotion_candidate_artifacts
    ADD CONSTRAINT uq_promotion_artifact_seq UNIQUE (candidate_id, sequence)
;;
ALTER TABLE ONLY strategies.promotion_candidates
    ADD CONSTRAINT uq_promotion_candidate_identity UNIQUE (strategy_family, name, version)
;;
ALTER TABLE ONLY trading.idempotency_keys
    ADD CONSTRAINT idempotency_keys_pkey PRIMARY KEY (key)
;;
ALTER TABLE ONLY trading.orders
    ADD CONSTRAINT orders_internal_order_id_key UNIQUE (internal_order_id)
;;
ALTER TABLE ONLY trading.orders
    ADD CONSTRAINT orders_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.paper_balances
    ADD CONSTRAINT paper_balances_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.paper_event_outbox
    ADD CONSTRAINT paper_event_outbox_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.paper_funding_settlements
    ADD CONSTRAINT paper_funding_settlements_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.paper_orders
    ADD CONSTRAINT paper_orders_order_id_key UNIQUE (order_id)
;;
ALTER TABLE ONLY trading.paper_orders
    ADD CONSTRAINT paper_orders_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.paper_positions
    ADD CONSTRAINT paper_positions_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.portfolio_snapshots
    ADD CONSTRAINT portfolio_snapshots_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.positions
    ADD CONSTRAINT positions_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.risk_state
    ADD CONSTRAINT risk_state_environment_key UNIQUE (environment)
;;
ALTER TABLE ONLY trading.risk_state
    ADD CONSTRAINT risk_state_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.sandbox_equity_curves
    ADD CONSTRAINT sandbox_equity_curves_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.shadow_orders
    ADD CONSTRAINT shadow_orders_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.trade_groups
    ADD CONSTRAINT trade_groups_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.trade_intents
    ADD CONSTRAINT trade_intents_pkey PRIMARY KEY (id)
;;
ALTER TABLE ONLY trading.paper_funding_settlements
    ADD CONSTRAINT uq_paper_funding_settlement UNIQUE (funding_event_id, strategy_id, symbol)
;;
ALTER TABLE ONLY trading.paper_positions
    ADD CONSTRAINT uq_paper_pos_venue_sym_strat UNIQUE (venue, symbol, strategy_id)
;;
ALTER TABLE ONLY trading.positions
    ADD CONSTRAINT uq_position_env_sym_strat UNIQUE (environment, symbol, strategy_id)
;;
CREATE INDEX ix_audit_events_actor ON audit.events USING btree (actor)
;;
CREATE INDEX ix_audit_events_created_at ON audit.events USING btree (created_at)
;;
CREATE INDEX ix_audit_events_source ON audit.events USING btree (source)
;;
CREATE INDEX ix_audit_events_target ON audit.events USING btree (target)
;;
CREATE INDEX ix_audit_events_trace ON audit.events USING btree (trace_id)
;;
CREATE INDEX ix_audit_events_type ON audit.events USING btree (event_type, created_at)
;;
CREATE INDEX ix_bt_jobs_lookup ON backtest.backtest_jobs USING btree (strategy_id, symbol, created_at DESC)
;;
CREATE INDEX ix_bt_jobs_status ON backtest.backtest_jobs USING btree (status)
;;
CREATE INDEX ix_bt_results_job ON backtest.backtest_results USING btree (job_id)
;;
CREATE INDEX ix_bt_trades_result ON backtest.backtest_trades USING btree (result_id, seq)
;;
CREATE INDEX ix_equity_curves_report ON evaluation.equity_curves USING btree (report_id, "timestamp")
;;
CREATE INDEX ix_eval_reports_candidate ON evaluation.evaluation_reports USING btree (candidate_id)
;;
CREATE INDEX ix_eval_reports_strategy ON evaluation.evaluation_reports USING btree (strategy_id, evaluated_at)
;;
CREATE INDEX ix_eval_reports_type ON evaluation.evaluation_reports USING btree (evaluation_type, evaluated_at)
;;
CREATE INDEX ix_evals_strategy ON evaluation.strategy_evaluations USING btree (strategy_id, evaluated_at)
;;
CREATE INDEX ix_portfolio_evals_env ON evaluation.portfolio_evaluations USING btree (environment, evaluated_at)
;;
CREATE UNIQUE INDEX uq_eval_reports_harvester_window ON evaluation.evaluation_reports USING btree (strategy_id, environment, evaluation_type, period_start, period_end) WHERE ((evaluation_type)::text = ANY (ARRAY[('live'::character varying)::text, ('sandbox'::character varying)::text, ('shadow'::character varying)::text]))
;;
CREATE INDEX candles_open_time_idx ON market_data.candles USING btree (open_time DESC)
;;
CREATE INDEX derivatives_metrics_ts_idx ON market_data.derivatives_metrics USING btree (ts DESC)
;;
CREATE INDEX ix_backfill_requester ON market_data.candle_backfill_jobs USING btree (requested_by, status)
;;
CREATE INDEX ix_backfill_series ON market_data.candle_backfill_jobs USING btree (exchange, symbol, "interval")
;;
CREATE INDEX ix_backfill_status ON market_data.candle_backfill_jobs USING btree (status)
;;
CREATE INDEX ix_candles_symbol_interval_time ON market_data.candles USING btree (symbol, "interval", open_time)
;;
CREATE INDEX ix_derivatives_metrics_symbol_time ON market_data.derivatives_metrics USING btree (symbol, ts DESC)
;;
CREATE INDEX ix_funding_rates_symbol_time ON market_data.funding_rates USING btree (symbol, funding_time)
;;
CREATE INDEX ix_instruments_class_active ON market_data.instruments USING btree (asset_class, is_active)
;;
CREATE INDEX ix_kline_taker_flow_symbol_interval_time ON market_data.kline_taker_flow USING btree (symbol, "interval", open_time DESC)
;;
CREATE INDEX ix_liquidations_symbol_time ON market_data.liquidations USING btree (symbol, ts DESC)
;;
CREATE INDEX ix_squeeze_outcomes_recent ON market_data.squeeze_outcomes USING btree (exchange, direction, horizon_hours, ts DESC)
;;
CREATE INDEX ix_squeeze_scores_rank ON market_data.squeeze_scores USING btree (exchange, direction, ts DESC, score DESC)
;;
CREATE INDEX ix_watchlist_entries_owner ON market_data.watchlist_entries USING btree (owner)
;;
CREATE INDEX kline_taker_flow_open_time_idx ON market_data.kline_taker_flow USING btree (open_time DESC)
;;
CREATE INDEX liquidations_ts_idx ON market_data.liquidations USING btree (ts DESC)
;;
CREATE INDEX squeeze_outcomes_ts_idx ON market_data.squeeze_outcomes USING btree (ts DESC)
;;
CREATE INDEX squeeze_scores_ts_idx ON market_data.squeeze_scores USING btree (ts DESC)
;;
CREATE UNIQUE INDEX uq_liquidations_event ON market_data.liquidations USING btree (exchange, symbol, ts, liquidated_position, price, qty)
;;
CREATE INDEX ix_narrative_dashboard_snapshots_latest ON narrative.dashboard_snapshots USING btree (view_key, generated_at DESC)
;;
CREATE INDEX ix_narrative_observations_series ON narrative.observations USING btree (entity_type, entity_id, metric, observed_at DESC)
;;
CREATE INDEX ix_narrative_observations_type_time ON narrative.observations USING btree (entity_type, observed_at)
;;
CREATE INDEX ix_news_ai_analyses_article ON news.ai_analyses USING btree (article_id)
;;
CREATE INDEX ix_news_analysis_outcomes_horizon ON news.analysis_outcomes USING btree (impact_horizon)
;;
CREATE INDEX ix_news_article_assets_asset ON news.article_assets USING btree (asset)
;;
CREATE INDEX ix_news_article_assets_symbol ON news.article_assets USING btree (symbol)
;;
CREATE INDEX ix_news_articles_cluster ON news.articles USING btree (cluster_id)
;;
CREATE INDEX ix_news_articles_content_status ON news.articles USING btree (content_status)
;;
CREATE INDEX ix_news_articles_published_at ON news.articles USING btree (published_at DESC)
;;
CREATE INDEX ix_news_feedback_article ON news.feedback USING btree (article_id)
;;
CREATE UNIQUE INDEX uq_news_ai_analyses_active ON news.ai_analyses USING btree (article_id) WHERE ((status)::text = ANY ((ARRAY['queued'::character varying, 'running'::character varying])::text[]))
;;
CREATE UNIQUE INDEX uq_news_feedback_analysis ON news.feedback USING btree (analysis_id) WHERE ((target)::text = 'analysis'::text)
;;
CREATE UNIQUE INDEX uq_news_feedback_mapping ON news.feedback USING btree (article_id, asset) WHERE ((target)::text = 'mapping'::text)
;;
CREATE INDEX ix_allocation_state_env ON portfolio.allocation_state USING btree (environment)
;;
CREATE INDEX ix_allocation_state_strategy ON portfolio.allocation_state USING btree (strategy_id)
;;
CREATE INDEX ix_portfolio_event_outbox_aggregate_id ON portfolio.event_outbox USING btree (aggregate_id) WHERE (aggregate_id IS NOT NULL)
;;
CREATE INDEX ix_portfolio_event_outbox_event_type ON portfolio.event_outbox USING btree (event_type)
;;
CREATE INDEX ix_portfolio_event_outbox_pending ON portfolio.event_outbox USING btree (next_attempt_at) WHERE ((status)::text = 'pending'::text)
;;
CREATE INDEX ix_portfolio_positions_env ON portfolio.positions USING btree (environment)
;;
CREATE INDEX ix_portfolio_positions_env_venue ON portfolio.positions USING btree (environment, venue)
;;
CREATE INDEX ix_portfolio_positions_strategy ON portfolio.positions USING btree (strategy_id)
;;
CREATE INDEX ix_portfolio_positions_symbol ON portfolio.positions USING btree (symbol)
;;
CREATE INDEX ix_portfolio_snapshots_env_time ON portfolio.snapshots USING btree (environment, snapshot_at)
;;
CREATE INDEX ix_positions_exit_method ON portfolio.positions USING btree (exit_method) WHERE (exit_method IS NOT NULL)
;;
CREATE INDEX ix_research_signals_event_type ON research.signals USING btree (event_type)
;;
CREATE INDEX ix_research_signals_observed_at ON research.signals USING btree (observed_at)
;;
CREATE INDEX ix_artifacts_candidate ON strategies.candidate_artifacts USING btree (candidate_id, artifact_type)
;;
CREATE INDEX ix_candidates_family ON strategies.strategy_candidates USING btree (family)
;;
CREATE INDEX ix_candidates_parent ON strategies.strategy_candidates USING btree (parent_strategy_id)
;;
CREATE INDEX ix_candidates_stage ON strategies.strategy_candidates USING btree (stage)
;;
CREATE INDEX ix_promotion_artifacts_candidate ON strategies.promotion_candidate_artifacts USING btree (candidate_id, sequence)
;;
CREATE INDEX ix_promotion_candidates_active ON strategies.promotion_candidates USING btree (is_active)
;;
CREATE INDEX ix_promotion_candidates_family ON strategies.promotion_candidates USING btree (strategy_family)
;;
CREATE INDEX ix_promotion_candidates_stage ON strategies.promotion_candidates USING btree (current_stage)
;;
CREATE INDEX ix_promotion_records_strategy ON strategies.promotion_records USING btree (strategy_id, promoted_at)
;;
CREATE INDEX ix_promotion_stages_strategy ON strategies.promotion_stages USING btree (strategy_id, promoted_at)
;;
CREATE INDEX ix_strategies_event_outbox_aggregate_id ON strategies.event_outbox USING btree (aggregate_id) WHERE (aggregate_id IS NOT NULL)
;;
CREATE INDEX ix_strategies_event_outbox_event_type ON strategies.event_outbox USING btree (event_type)
;;
CREATE INDEX ix_strategies_event_outbox_pending ON strategies.event_outbox USING btree (next_attempt_at) WHERE ((status)::text = 'pending'::text)
;;
CREATE INDEX ix_orders_strategy ON trading.orders USING btree (strategy_id, created_at)
;;
CREATE INDEX ix_orders_symbol ON trading.orders USING btree (symbol, created_at)
;;
CREATE INDEX ix_paper_funding_settlement_symbol_time ON trading.paper_funding_settlements USING btree (symbol, settled_at)
;;
CREATE INDEX ix_paper_orders_strategy ON trading.paper_orders USING btree (strategy_id, created_at)
;;
CREATE INDEX ix_paper_orders_symbol ON trading.paper_orders USING btree (symbol, created_at)
;;
CREATE INDEX ix_portfolio_snapshots_env_time ON trading.portfolio_snapshots USING btree (environment, snapshot_at)
;;
CREATE INDEX ix_positions_env ON trading.positions USING btree (environment)
;;
CREATE INDEX ix_positions_strategy ON trading.positions USING btree (strategy_id)
;;
CREATE INDEX ix_positions_trade_group ON trading.positions USING btree (trade_group_id)
;;
CREATE INDEX ix_risk_state_environment ON trading.risk_state USING btree (environment)
;;
CREATE INDEX ix_sandbox_equity_env_time ON trading.sandbox_equity_curves USING btree (environment, snapshot_at)
;;
CREATE INDEX ix_sandbox_equity_strategy ON trading.sandbox_equity_curves USING btree (strategy_id, snapshot_at)
;;
CREATE INDEX ix_shadow_orders_strategy ON trading.shadow_orders USING btree (strategy_id, created_at)
;;
CREATE INDEX ix_trade_intents_strategy_time ON trading.trade_intents USING btree (strategy_id, created_at)
;;
CREATE INDEX ix_trading_paper_event_outbox_aggregate_id ON trading.paper_event_outbox USING btree (aggregate_id) WHERE (aggregate_id IS NOT NULL)
;;
CREATE INDEX ix_trading_paper_event_outbox_event_type ON trading.paper_event_outbox USING btree (event_type)
;;
CREATE INDEX ix_trading_paper_event_outbox_pending ON trading.paper_event_outbox USING btree (next_attempt_at) WHERE ((status)::text = 'pending'::text)
;;
CREATE TRIGGER trg_audit_manual_eval_insert BEFORE INSERT ON evaluation.evaluation_reports FOR EACH ROW EXECUTE FUNCTION audit.flag_manual_evaluation_insert()
;;
CREATE TRIGGER trg_audit_strategies_governance AFTER UPDATE ON strategies.strategies FOR EACH ROW EXECUTE FUNCTION audit.log_strategies_governance_change()
;;
ALTER TABLE ONLY backtest.backtest_results
    ADD CONSTRAINT backtest_results_job_id_fkey FOREIGN KEY (job_id) REFERENCES backtest.backtest_jobs(id) ON DELETE CASCADE
;;
ALTER TABLE ONLY backtest.backtest_trades
    ADD CONSTRAINT backtest_trades_result_id_fkey FOREIGN KEY (result_id) REFERENCES backtest.backtest_results(id) ON DELETE CASCADE
;;
ALTER TABLE ONLY backtest.backtest_jobs
    ADD CONSTRAINT fk_bt_job_result FOREIGN KEY (result_id) REFERENCES backtest.backtest_results(id) ON DELETE SET NULL
;;
ALTER TABLE ONLY evaluation.equity_curves
    ADD CONSTRAINT equity_curves_report_id_fkey FOREIGN KEY (report_id) REFERENCES evaluation.evaluation_reports(id)
;;
ALTER TABLE ONLY news.ai_analyses
    ADD CONSTRAINT ai_analyses_article_id_fkey FOREIGN KEY (article_id) REFERENCES news.articles(article_id) ON DELETE CASCADE
;;
ALTER TABLE ONLY news.analysis_outcomes
    ADD CONSTRAINT analysis_outcomes_analysis_id_fkey FOREIGN KEY (analysis_id) REFERENCES news.ai_analyses(analysis_id) ON DELETE CASCADE
;;
ALTER TABLE ONLY news.article_assets
    ADD CONSTRAINT article_assets_article_id_fkey FOREIGN KEY (article_id) REFERENCES news.articles(article_id) ON DELETE CASCADE
;;
ALTER TABLE ONLY news.feedback
    ADD CONSTRAINT feedback_analysis_id_fkey FOREIGN KEY (analysis_id) REFERENCES news.ai_analyses(analysis_id) ON DELETE CASCADE
;;
ALTER TABLE ONLY news.feedback
    ADD CONSTRAINT feedback_article_id_fkey FOREIGN KEY (article_id) REFERENCES news.articles(article_id) ON DELETE CASCADE
;;
ALTER TABLE ONLY research.outcomes
    ADD CONSTRAINT outcomes_signal_id_fkey FOREIGN KEY (signal_id) REFERENCES research.signals(signal_id) ON DELETE CASCADE
;;
ALTER TABLE ONLY strategies.candidate_artifacts
    ADD CONSTRAINT candidate_artifacts_candidate_id_fkey FOREIGN KEY (candidate_id) REFERENCES strategies.strategy_candidates(id)
;;
ALTER TABLE ONLY strategies.promotion_candidate_artifacts
    ADD CONSTRAINT promotion_candidate_artifacts_candidate_id_fkey FOREIGN KEY (candidate_id) REFERENCES strategies.promotion_candidates(candidate_id) ON DELETE CASCADE
;;
SELECT create_hypertable('market_data.candles', 'open_time', chunk_time_interval => INTERVAL '7 days', if_not_exists => TRUE)
;;
ALTER TABLE market_data.candles SET (timescaledb.compress, timescaledb.compress_segmentby = 'symbol, interval', timescaledb.compress_orderby = 'open_time DESC')
;;
SELECT add_compression_policy('market_data.candles', INTERVAL '30 days', if_not_exists => TRUE)
;;
SELECT create_hypertable('market_data.derivatives_metrics', 'ts', chunk_time_interval => INTERVAL '7 days', if_not_exists => TRUE)
;;
ALTER TABLE market_data.derivatives_metrics SET (timescaledb.compress, timescaledb.compress_segmentby = 'exchange, symbol')
;;
SELECT add_compression_policy('market_data.derivatives_metrics', INTERVAL '14 days', if_not_exists => TRUE)
;;
SELECT create_hypertable('market_data.kline_taker_flow', 'open_time', chunk_time_interval => INTERVAL '7 days', if_not_exists => TRUE)
;;
ALTER TABLE market_data.kline_taker_flow SET (timescaledb.compress, timescaledb.compress_segmentby = 'exchange, symbol, interval')
;;
SELECT add_compression_policy('market_data.kline_taker_flow', INTERVAL '14 days', if_not_exists => TRUE)
;;
SELECT create_hypertable('market_data.liquidations', 'ts', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE)
;;
ALTER TABLE market_data.liquidations SET (timescaledb.compress, timescaledb.compress_segmentby = 'exchange, symbol')
;;
SELECT add_compression_policy('market_data.liquidations', INTERVAL '7 days', if_not_exists => TRUE)
;;
SELECT add_retention_policy('market_data.liquidations', INTERVAL '180 days', if_not_exists => TRUE)
;;
SELECT create_hypertable('market_data.squeeze_scores', 'ts', chunk_time_interval => INTERVAL '7 days', if_not_exists => TRUE)
;;
ALTER TABLE market_data.squeeze_scores SET (timescaledb.compress, timescaledb.compress_segmentby = 'exchange, symbol, direction')
;;
SELECT add_compression_policy('market_data.squeeze_scores', INTERVAL '14 days', if_not_exists => TRUE)
;;
SELECT create_hypertable('market_data.squeeze_outcomes', 'ts', chunk_time_interval => INTERVAL '30 days', if_not_exists => TRUE)
