## 4. Event-Driven Workflow Design

### 4.1 Event Bus Topology (NATS JetStream)

**Streams** (persistent, replayable):

| Stream | Subjects | Retention | Purpose |
|--------|----------|-----------|---------|
| `MARKET` | `market.>` | Time-based (7d) + size cap | Raw and normalized market data |
| `FEATURES` | `features.>` | Time-based (7d) | Computed features |
| `SIGNALS` | `signals.>` | Limits-based (by count) | Regime, strategy, sizing, risk decisions |
| `ORDERS` | `orders.>` | Limits-based | Order lifecycle events |
| `PORTFOLIO` | `portfolio.>` | Last-value per subject | Portfolio state changes |
| `EVALUATION` | `eval.>` | Time-based (90d) | Performance evaluations |
| `GOVERNANCE` | `gov.>` | Time-based (1y) | Approvals, promotions, overrides |
| `SYSTEM` | `system.>` | Time-based (30d) | Health, alerts, incidents, config changes |
| `AUDIT` | `audit.>` | Unlimited (append-only) | Immutable audit trail |

**Subject naming convention:** `{domain}.{entity}.{action}.{qualifier}`

Examples:
- `market.candle.closed.BTC-USDT.1m`
- `signals.regime.detected.BTC-USDT`
- `signals.intent.created.BTC-USDT`
- `signals.intent.sized.BTC-USDT`
- `signals.intent.approved.BTC-USDT`
- `signals.intent.rejected.BTC-USDT`
- `orders.spot.filled.BTC-USDT`
- `portfolio.position.updated.BTC-USDT`
- `eval.strategy.completed.momentum-v2`
- `gov.strategy.promoted.momentum-v2`
- `system.agent.heartbeat.regime-agent`
- `audit.decision.logged`

### 4.2 Consumer Groups

Each service creates a **durable consumer** on the streams it needs. NATS JetStream delivers messages to exactly one member of a consumer group, enabling horizontal scaling.

```
market-data-svc          --> publishes to MARKET stream
feature-engine-svc       --> consumes MARKET, publishes to FEATURES
regime-agent             --> consumes FEATURES, publishes to SIGNALS
strategy-decision-agent  --> consumes SIGNALS (regime), FEATURES, publishes to SIGNALS (intent)
position-sizing-agent    --> consumes SIGNALS (intent), publishes to SIGNALS (sized)
risk-engine-svc          --> called via sync RPC (NOT event consumer for approval path)
live-execution-svc       --> consumes SIGNALS (approved), publishes to ORDERS
paper-execution-svc      --> consumes SIGNALS (approved), publishes to ORDERS
evaluation-svc           --> consumes ORDERS, PORTFOLIO, EVALUATION
learning-agent           --> consumes EVALUATION
audit-svc                --> consumes ALL streams (wildcard)
notification-svc         --> consumes SYSTEM, SIGNALS (rejections), ORDERS (failures)
```

### 4.3 The Risk Engine Exception

The risk engine is deliberately **NOT** an event consumer in the approval path. Rationale:

1. **Synchronous blocking** — the position sizing agent must WAIT for approval before the intent reaches execution.
2. **Guaranteed single-processing** — no risk of duplicate approvals from competing consumers.
3. **Timeout enforcement** — if the risk engine doesn't respond in 500ms, the intent is auto-rejected (fail-closed).

**Implementation:** The position sizing agent calls the risk engine synchronously (HTTP). The risk engine returns `APPROVED`, `REJECTED`, or `MODIFIED` (e.g., reduced size). The agent publishes the appropriate downstream event.

The risk engine still **publishes events** for audit and monitoring — it just doesn't consume them for the approval path.

### 4.4 Exactly-Once Processing

NATS JetStream provides at-least-once delivery. We achieve effectively-once processing via:

1. **Idempotency keys.** Every event carries a unique `event_id` (UUIDv7 for time-ordering). Consumers track processed IDs in a Redis set with TTL.
2. **Deduplication window.** NATS JetStream supports server-side deduplication within a configurable window (2 minutes).
3. **Idempotent state transitions.** Order state machine transitions are idempotent — processing "filled" for an already-filled order is a no-op.

### 4.5 Backpressure and Flow Control

- **Per-consumer pending limits.** Each consumer has a max pending (ack-wait) limit. If a consumer falls behind, NATS stops delivering.
- **Stale data detection.** Feature engine and regime agent check event timestamps. Events older than a configurable threshold (e.g., 5s for live) are flagged stale.
- **Dead letter handling.** After N retries (default 3), failed messages go to `{stream}.DLQ` subjects.

---

## 5. Event Taxonomy and Schema Proposal

### 5.1 Event Envelope

Every event follows this envelope:

```python
@dataclass
class EventEnvelope:
    event_id: str  # UUIDv7 (time-sortable)
    event_type: str  # e.g., "market.candle.closed"
    timestamp: datetime  # when produced (UTC)
    source: str  # producing service ID
    version: str  # schema version (semver)
    trace_id: str  # correlation ID across the signal chain
    causation_id: str | None  # event_id of the causing event
    environment: str  # "live", "paper", "backtest", "shadow"
    payload: dict  # event-specific data
    metadata: dict  # optional: latency, sequence, etc.
```

The `environment` field ensures live, paper, backtest, and shadow events are distinguishable even in the same pipeline.

### 5.2 Core Event Types

#### Market Data Events

```python
class CandleClosedPayload:
    exchange: str  # "binance", "bybit"
    symbol: str  # "BTC-USDT" (normalized)
    interval: str  # "1m", "5m", "1h", "1d"
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    quote_volume: Decimal
    trade_count: int
    candle_open_time: datetime
    candle_close_time: datetime


class TickerUpdatedPayload:
    exchange: str
    symbol: str
    bid: Decimal
    ask: Decimal
    last: Decimal
    volume_24h: Decimal
    timestamp: datetime


class OrderBookSnapshotPayload:
    exchange: str
    symbol: str
    bids: list[tuple[Decimal, Decimal]]  # price, qty (top N levels)
    asks: list[tuple[Decimal, Decimal]]
    timestamp: datetime


class FundingUpdatedPayload:
    exchange: str
    symbol: str
    funding_rate: Decimal
    next_funding_time: datetime


class ExchangeHealthPayload:
    exchange: str
    status: str  # "healthy", "degraded", "down"
    latency_ms: int
    last_successful_request: datetime
    error_rate_1m: float
```

#### Signal Chain Events

```python
class FeaturesComputedPayload:
    symbol: str
    interval: str
    feature_set_version: str
    features: dict[str, float]
    computed_at: datetime


class RegimeDetectedPayload:
    symbol: str
    regime: str  # "trending_up", "trending_down", "ranging",
    # "breakout", "high_volatility", "low_liquidity", "risk_off"
    confidence: float
    previous_regime: str | None
    regime_duration_minutes: int
    agent_decision: AgentDecision


class SignalIntentCreatedPayload:
    symbol: str
    direction: str  # "long", "short", "close_long", "close_short"
    strategy_id: str
    strategy_version: str
    entry_price_target: Decimal | None
    stop_loss: Decimal | None
    take_profit: Decimal | None
    time_horizon: str  # "scalp", "intraday", "swing"
    urgency: str  # "immediate", "limit_patient", "conditional"
    agent_decision: AgentDecision


class SignalIntentSizedPayload:
    symbol: str
    direction: str
    strategy_id: str
    strategy_version: str
    quantity: Decimal
    notional_value: Decimal
    risk_amount: Decimal  # max loss if stop hit
    portfolio_weight: Decimal
    sizing_rationale: dict
    agent_decision: AgentDecision


class SignalIntentApprovedPayload:
    symbol: str
    direction: str
    strategy_id: str
    quantity: Decimal  # may be reduced by risk engine
    modifications: list[str]  # what risk engine changed
    risk_checks_passed: list[str]
    risk_utilization: dict


class SignalIntentRejectedPayload:
    symbol: str
    direction: str
    strategy_id: str
    rejection_reasons: list[str]
    risk_checks_failed: list[dict]
    risk_utilization: dict
```

#### Order Lifecycle Events

```python
class OrderCreatedPayload:
    internal_order_id: str
    exchange_order_id: str | None
    symbol: str
    side: str  # "buy", "sell"
    order_type: str  # "market", "limit", "stop_market", "stop_limit"
    quantity: Decimal
    price: Decimal | None
    strategy_id: str


class OrderFilledPayload:
    internal_order_id: str
    exchange_order_id: str
    symbol: str
    side: str
    filled_quantity: Decimal
    remaining_quantity: Decimal
    fill_price: Decimal
    fee: Decimal
    fee_currency: str
    slippage_bps: Decimal
    latency_ms: int


class OrderTerminalPayload:
    internal_order_id: str
    exchange_order_id: str | None
    symbol: str
    reason: str
    terminal_state: str  # "cancelled", "rejected", "expired"
```

#### Portfolio Events

```python
class PositionUpdatedPayload:
    symbol: str
    side: str  # "long", "short", "flat"
    quantity: Decimal
    avg_entry_price: Decimal
    current_price: Decimal
    unrealized_pnl: Decimal
    realized_pnl: Decimal


class BalanceUpdatedPayload:
    total_equity: Decimal
    available_balance: Decimal
    margin_used: Decimal
    unrealized_pnl: Decimal
    daily_pnl: Decimal
    drawdown_from_peak: Decimal
```

#### Governance Events

```python
class StrategyPromotedPayload:
    strategy_id: str
    from_stage: str
    to_stage: str
    approved_by: str  # operator ID or "auto"
    evaluation_summary: dict
    conditions: list[str]


class OverrideExecutedPayload:
    override_type: str  # "pause_strategy", "force_close", "kill_switch"
    target: str  # strategy_id, symbol, or "global"
    operator_id: str
    reason: str
    previous_state: dict
    new_state: dict
```

### 5.3 Schema Versioning

- Versioned via semver in envelope `version` field.
- **Backward-compatible** changes (new optional fields) = minor bump. Old consumers ignore new fields.
- **Breaking** changes (removed/renamed fields) = major bump, published on new subject (e.g., `market.candle.closed.v2`).
- Schemas live in `platform-events` shared package. CI validates backward compatibility.
- No external schema registry needed for MVP.

---

## 6. Data Model / Database Schema Proposal

### 6.1 Database Strategy

Each service owns a **schema** within a shared PostgreSQL instance (MVP) or separate databases (scale-out).

```
PostgreSQL Instance
├── schema: market_data      (market-data-svc)
├── schema: features         (feature-engine-svc)
├── schema: strategies       (strategy-registry-svc, promotion-svc)
├── schema: trading          (execution services, portfolio)
├── schema: evaluation       (evaluation-svc)
├── schema: audit            (audit-svc) — append-only, partitioned
├── schema: system           (notifications, config, admin)
```

### 6.2 Core Tables

#### market_data schema

```sql
CREATE TABLE market_data.candles (
    id              BIGINT GENERATED ALWAYS AS IDENTITY,
    exchange        TEXT NOT NULL,
    symbol          TEXT NOT NULL,
    interval        TEXT NOT NULL,
    open_time       TIMESTAMPTZ NOT NULL,
    close_time      TIMESTAMPTZ NOT NULL,
    open            NUMERIC(20, 8) NOT NULL,
    high            NUMERIC(20, 8) NOT NULL,
    low             NUMERIC(20, 8) NOT NULL,
    close           NUMERIC(20, 8) NOT NULL,
    volume          NUMERIC(30, 8) NOT NULL,
    quote_volume    NUMERIC(30, 8) NOT NULL,
    trade_count     INTEGER,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (id, open_time)
) PARTITION BY RANGE (open_time);
-- Partition monthly

CREATE INDEX idx_candles_lookup
    ON market_data.candles (symbol, interval, open_time DESC);

CREATE TABLE market_data.exchange_health (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    exchange        TEXT NOT NULL,
    status          TEXT NOT NULL,
    latency_ms      INTEGER,
    error_rate_1m   NUMERIC(5, 4),
    checked_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

#### features schema

```sql
CREATE TABLE features.feature_definitions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            TEXT NOT NULL,
    version         TEXT NOT NULL,
    description     TEXT,
    computation     JSONB NOT NULL,
    dependencies    TEXT[] NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (name, version)
);

CREATE TABLE features.feature_values (
    id              BIGINT GENERATED ALWAYS AS IDENTITY,
    symbol          TEXT NOT NULL,
    interval        TEXT NOT NULL,
    feature_set_version TEXT NOT NULL,
    computed_at     TIMESTAMPTZ NOT NULL,
    features        JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (id, computed_at)
) PARTITION BY RANGE (computed_at);

CREATE INDEX idx_feature_values_lookup
    ON features.feature_values (symbol, interval, computed_at DESC);
```

#### strategies schema

```sql
CREATE TABLE strategies.strategies (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            TEXT NOT NULL,
    family          TEXT NOT NULL,       -- 'momentum', 'mean_reversion', 'breakout'
    version         TEXT NOT NULL,
    description     TEXT,
    config          JSONB NOT NULL,
    parameter_bounds JSONB NOT NULL,     -- allowed tuning ranges
    required_features TEXT[] NOT NULL,
    supported_regimes TEXT[] NOT NULL,
    supported_assets TEXT[],             -- NULL = all approved assets
    author          TEXT NOT NULL,       -- 'learning-agent-v2', 'manual:operator_id'
    lineage         JSONB,              -- training data, parent strategy
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (name, version)
);

CREATE TABLE strategies.promotion_stages (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    strategy_id     UUID NOT NULL REFERENCES strategies.strategies(id),
    stage           TEXT NOT NULL,
    entered_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    exited_at       TIMESTAMPTZ,
    gate_result     JSONB,
    approved_by     TEXT,
    notes           TEXT,
    UNIQUE (strategy_id, stage)
);
-- Stages: 'proposed', 'backtesting', 'backtested', 'walk_forward',
--          'walk_forward_validated', 'sandbox', 'sandbox_validated',
--          'shadow', 'shadow_validated', 'approved', 'live', 'retired', 'rejected'

CREATE TABLE strategies.strategy_params (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    strategy_id     UUID NOT NULL REFERENCES strategies.strategies(id),
    param_version   TEXT NOT NULL,
    params          JSONB NOT NULL,
    tuned_by        TEXT NOT NULL,
    tuned_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    performance_context JSONB,
    UNIQUE (strategy_id, param_version)
);
```

#### trading schema

```sql
CREATE TABLE trading.trade_intents (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trace_id            TEXT NOT NULL,
    environment         TEXT NOT NULL,
    symbol              TEXT NOT NULL,
    direction           TEXT NOT NULL,
    strategy_id         UUID NOT NULL,
    strategy_version    TEXT NOT NULL,
    -- Signal phase
    signal_created_at   TIMESTAMPTZ NOT NULL,
    entry_price_target  NUMERIC(20, 8),
    stop_loss           NUMERIC(20, 8),
    take_profit         NUMERIC(20, 8),
    -- Sizing phase
    quantity            NUMERIC(20, 8),
    notional_value      NUMERIC(20, 8),
    risk_amount         NUMERIC(20, 8),
    sizing_rationale    JSONB,
    -- Risk phase
    risk_decision       TEXT,
    risk_checks         JSONB,
    risk_decided_at     TIMESTAMPTZ,
    -- Execution phase
    execution_status    TEXT,
    execution_started_at TIMESTAMPTZ,
    execution_completed_at TIMESTAMPTZ,
    -- Outcome
    avg_fill_price      NUMERIC(20, 8),
    total_filled_qty    NUMERIC(20, 8),
    total_fees          NUMERIC(20, 8),
    slippage_bps        NUMERIC(10, 4),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_trade_intents_lookup
    ON trading.trade_intents (symbol, environment, created_at DESC);
CREATE INDEX idx_trade_intents_strategy
    ON trading.trade_intents (strategy_id, created_at DESC);

CREATE TABLE trading.orders (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trade_intent_id     UUID NOT NULL REFERENCES trading.trade_intents(id),
    environment         TEXT NOT NULL,
    exchange            TEXT NOT NULL,
    exchange_order_id   TEXT,
    symbol              TEXT NOT NULL,
    side                TEXT NOT NULL,
    order_type          TEXT NOT NULL,
    quantity            NUMERIC(20, 8) NOT NULL,
    price               NUMERIC(20, 8),
    status              TEXT NOT NULL,
    filled_quantity     NUMERIC(20, 8) DEFAULT 0,
    avg_fill_price      NUMERIC(20, 8),
    fee                 NUMERIC(20, 8) DEFAULT 0,
    fee_currency        TEXT,
    submitted_at        TIMESTAMPTZ,
    last_update_at      TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE trading.positions (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    environment         TEXT NOT NULL,
    symbol              TEXT NOT NULL,
    side                TEXT NOT NULL,
    quantity            NUMERIC(20, 8) NOT NULL DEFAULT 0,
    avg_entry_price     NUMERIC(20, 8),
    unrealized_pnl      NUMERIC(20, 8) DEFAULT 0,
    realized_pnl        NUMERIC(20, 8) DEFAULT 0,
    opened_at           TIMESTAMPTZ,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (environment, symbol)
);

CREATE TABLE trading.portfolio_snapshots (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY,
    environment         TEXT NOT NULL,
    snapshot_time       TIMESTAMPTZ NOT NULL,
    total_equity        NUMERIC(20, 8) NOT NULL,
    available_balance   NUMERIC(20, 8) NOT NULL,
    margin_used         NUMERIC(20, 8) DEFAULT 0,
    unrealized_pnl      NUMERIC(20, 8) DEFAULT 0,
    daily_pnl           NUMERIC(20, 8) DEFAULT 0,
    drawdown_from_peak  NUMERIC(10, 6) DEFAULT 0,
    positions           JSONB NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (id, snapshot_time)
) PARTITION BY RANGE (snapshot_time);
```

#### evaluation schema

```sql
CREATE TABLE evaluation.strategy_evaluations (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    strategy_id         UUID NOT NULL,
    strategy_version    TEXT NOT NULL,
    environment         TEXT NOT NULL,
    evaluation_type     TEXT NOT NULL,
    period_start        TIMESTAMPTZ NOT NULL,
    period_end          TIMESTAMPTZ NOT NULL,
    -- Core metrics
    total_return        NUMERIC(10, 6),
    annualized_return   NUMERIC(10, 6),
    sharpe_ratio        NUMERIC(10, 4),
    sortino_ratio       NUMERIC(10, 4),
    max_drawdown        NUMERIC(10, 6),
    calmar_ratio        NUMERIC(10, 4),
    win_rate            NUMERIC(5, 4),
    profit_factor       NUMERIC(10, 4),
    avg_trade_pnl       NUMERIC(20, 8),
    total_trades        INTEGER,
    -- Risk metrics
    avg_exposure        NUMERIC(10, 6),
    max_exposure        NUMERIC(10, 6),
    var_95              NUMERIC(20, 8),
    cvar_95             NUMERIC(20, 8),
    -- Breakdowns
    regime_performance  JSONB,
    asset_performance   JSONB,
    -- Quality
    data_quality_score  NUMERIC(5, 4),
    sample_size_adequate BOOLEAN,
    out_of_sample       BOOLEAN,
    walk_forward_folds  INTEGER,
    evaluated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    evaluator_version   TEXT NOT NULL
);
```

#### audit schema

```sql
CREATE TABLE audit.events (
    id              BIGINT GENERATED ALWAYS AS IDENTITY,
    event_id        TEXT NOT NULL,
    event_type      TEXT NOT NULL,
    timestamp       TIMESTAMPTZ NOT NULL,
    source          TEXT NOT NULL,
    trace_id        TEXT,
    environment     TEXT NOT NULL,
    actor           TEXT,
    action          TEXT NOT NULL,
    target          TEXT,
    payload         JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (id, timestamp)
) PARTITION BY RANGE (timestamp);

-- Enforce append-only: REVOKE UPDATE, DELETE on audit.events FROM audit_svc_role;

CREATE INDEX idx_audit_trace ON audit.events (trace_id, timestamp);
CREATE INDEX idx_audit_type ON audit.events (event_type, timestamp DESC);
CREATE INDEX idx_audit_actor ON audit.events (actor, timestamp DESC) WHERE actor IS NOT NULL;
```

### 6.3 Redis Usage

| Role | Pattern | Key Example |
|------|---------|-------------|
| **Feature cache** | KV with TTL | `features:{symbol}:{interval}` |
| **Portfolio state** | KV | `portfolio:{environment}:{symbol}` |
| **Idempotency** | Set with TTL | `idem:{consumer}:{event_id}` |
| **Rate limiting** | Sliding window | `ratelimit:{exchange}:{endpoint}` |
| **Real-time PnL** | KV + pub/sub | `pnl:{environment}:live` |
| **Risk state** | KV | `risk:{environment}:utilization` |

**Redis is NOT the source of truth.** PostgreSQL is. Redis can be rebuilt from PG + event replay.
