## 10. Dashboard Information Architecture

### 10.1 Navigation Structure

```
Dashboard
├── Overview (Executive)
│   ├── Portfolio summary (equity, PnL, drawdown)
│   ├── Active strategies count + health
│   ├── Risk utilization gauge
│   ├── Top alerts/incidents
│   └── 24h activity summary
│
├── Live Trading
│   ├── Active positions table
│   ├── Open orders table
│   ├── Recent fills feed
│   ├── Per-strategy P&L cards
│   ├── Real-time equity curve
│   └── Signal chain viewer (trace a signal from regime → execution)
│
├── Paper / Sandbox
│   ├── Active sandbox instances
│   ├── Per-sandbox positions and P&L
│   ├── Sandbox vs live comparison (shadow mode)
│   ├── Experimental sandbox list (learning agent)
│   └── Create new sandbox
│
├── Strategy Lab
│   ├── Strategy registry browser
│   │   ├── Filter by family, stage, asset, author
│   │   ├── Version history per strategy
│   │   └── Parameter comparison view
│   ├── Promotion pipeline kanban
│   │   └── Visual board: proposed → backtested → ... → live
│   ├── Candidate review queue
│   │   └── Pending approvals with evaluation summaries
│   └── Strategy detail page
│       ├── Config + parameters
│       ├── Evaluation history (all environments)
│       ├── Regime-specific performance breakdown
│       ├── Lineage (parent, training data, tuning history)
│       └── Promotion history with gate results
│
├── Evaluation & Research
│   ├── Backtest launcher
│   │   ├── Configure: strategy, date range, assets
│   │   ├── Walk-forward configuration
│   │   └── Queue and monitor running backtests
│   ├── Backtest results browser
│   │   ├── Performance metrics dashboard
│   │   ├── Trade-by-trade breakdown
│   │   ├── Equity curve with drawdown overlay
│   │   └── Regime breakdown charts
│   ├── Comparative analysis
│   │   ├── Side-by-side strategy comparison
│   │   ├── Correlation matrix
│   │   └── Combined portfolio simulation
│   └── Feature explorer
│       ├── Current feature values
│       ├── Feature importance rankings
│       └── Feature distribution charts
│
├── Risk & Governance
│   ├── Risk dashboard
│   │   ├── Current risk utilization vs limits
│   │   ├── Exposure breakdown (by asset, strategy, direction)
│   │   ├── Drawdown monitor
│   │   ├── Correlation heatmap
│   │   └── VaR / CVaR display
│   ├── Risk check log
│   │   ├── Recent approvals / rejections
│   │   ├── Near-miss report (checks that barely passed)
│   │   └── Risk check hit rate by type
│   ├── Audit trail browser
│   │   ├── Filterable event log
│   │   ├── Trace viewer (follow a trace_id)
│   │   └── Actor-based audit (what did operator X do?)
│   └── Governance controls
│       ├── Gate policy editor
│       ├── Risk threshold editor
│       └── Approved asset list manager
│
├── Agent Health & Ops
│   ├── Service status grid (up/down/degraded)
│   ├── Event bus metrics (lag, throughput, DLQ depth)
│   ├── Per-agent metrics
│   │   ├── Processing latency (p50, p95, p99)
│   │   ├── Decision frequency
│   │   ├── Error rate
│   │   └── Last heartbeat
│   ├── Feature engine health
│   │   ├── Feature freshness per symbol
│   │   ├── Computation latency
│   │   └── Failed computations
│   └── Exchange connectivity
│       ├── Per-exchange status
│       ├── API latency
│       ├── Rate limit utilization
│       └── WebSocket connection status
│
├── Alerts & Incidents
│   ├── Active incidents
│   ├── Alert history
│   ├── Alert configuration
│   │   ├── Threshold editors
│   │   ├── Channel configuration (Slack, email, PagerDuty)
│   │   └── Escalation policies
│   └── Alert analytics
│       ├── Alert frequency by type
│       ├── MTTA / MTTR
│       └── False positive rate
│
├── Replay & Simulation
│   ├── Replay launcher
│   │   ├── Select date range and speed
│   │   ├── Select strategies/agents
│   │   └── View replay in progress
│   ├── Replay results
│   └── What-if simulator
│       └── Modify parameters and re-run on historical data
│
└── Admin
    ├── Kill switch (prominent, one-click)
    ├── Maintenance mode toggle
    ├── Global risk multiplier slider
    ├── Per-strategy controls (pause/resume/retire)
    ├── Per-asset controls (enable/disable)
    ├── User management
    ├── API key management
    ├── System configuration
    └── Scheduled tasks (data cleanup, report generation)
```

### 10.2 Real-Time Data Flow

```
Backend Services
    │
    │ Events via NATS
    │
    v
WebSocket Aggregator Service
    │
    │ Subscribes to relevant NATS subjects
    │ Aggregates and throttles updates
    │ Manages per-client subscriptions
    │
    │ WebSocket (wss://)
    │
    v
React Dashboard
    │
    ├── WebSocket connection manager
    ├── Client-side state store (Zustand or Redux Toolkit)
    ├── Optimistic UI updates
    └── Reconnection with state sync
```

**Throttling strategy:**
- Portfolio/PnL updates: max 1/second to UI
- Order fills: real-time (no throttle)
- Feature values: every 5s
- Agent health/heartbeats: every 10s
- Alerts: real-time (no throttle)

**Why WebSocket over SSE:** Bidirectional — the dashboard needs to send subscription changes (e.g., "subscribe to BTC-USDT positions") without separate HTTP requests.

### 10.3 Dashboard Data Contracts

The API gateway exposes **purpose-built BFF endpoints**, not raw service APIs:

```
GET  /api/v1/overview                    # Executive summary aggregate
GET  /api/v1/trading/positions           # Current positions (live or paper)
GET  /api/v1/trading/orders              # Open and recent orders
GET  /api/v1/trading/signals/recent      # Recent signal chain events
GET  /api/v1/sandbox/instances           # Active sandbox list
GET  /api/v1/strategies                  # Strategy registry (paginated, filterable)
GET  /api/v1/strategies/{id}             # Strategy detail
GET  /api/v1/strategies/{id}/evaluations # Evaluation history
GET  /api/v1/evaluations/compare         # Side-by-side comparison
POST /api/v1/backtests                   # Launch backtest
GET  /api/v1/backtests/{id}              # Backtest status + results
GET  /api/v1/risk/utilization            # Current risk state
GET  /api/v1/risk/checks/recent          # Recent risk decisions
GET  /api/v1/audit/events                # Audit log (paginated, filterable)
GET  /api/v1/agents/health               # Agent status grid
GET  /api/v1/alerts/active               # Active alerts
POST /api/v1/admin/kill-switch           # Toggle kill switch
POST /api/v1/admin/override              # Execute operator override
WS   /ws/v1/live                         # WebSocket for real-time feeds
```

---

## 11. Security and Access Control Design

### 11.1 Role-Based Access Control

| Role | Description | Access |
|------|-------------|--------|
| **admin** | Full system control | All endpoints, all overrides, user management |
| **operator** | Day-to-day trading operations | Trading monitor, overrides (pause/resume/force-close), candidate approval, sandbox management |
| **researcher** | Strategy development and analysis | Strategy lab, backtest launcher, evaluation, feature explorer. NO live trading controls. |
| **viewer** | Read-only monitoring | Overview, trading monitor (read), risk dashboard. No write actions. |
| **service** | Inter-service communication | Specific API scopes per service. No dashboard access. |

### 11.2 Authentication

- **Dashboard:** JWT-based auth with refresh tokens. OAuth2/OIDC provider (Auth0, Keycloak, or self-hosted) for SSO.
- **API:** Bearer token (JWT) with role claims.
- **Inter-service:** mTLS within the Kubernetes cluster. Service accounts with scoped API keys for external calls.
- **Exchange APIs:** API keys stored in a secrets manager (Vault, AWS Secrets Manager, or K8s secrets as minimum). Never in environment variables in plain text. Rotated on schedule.

### 11.3 Authorization Model

```python
# Permission matrix — enforced at API gateway and per-service
PERMISSIONS = {
    "admin": ["*"],
    "operator": [
        "trading:read",
        "trading:override",
        "sandbox:read",
        "sandbox:create",
        "sandbox:delete",
        "strategy:read",
        "strategy:approve",
        "strategy:reject",
        "risk:read",
        "risk:configure",
        "audit:read",
        "agents:read",
        "alerts:read",
        "alerts:configure",
        "backtest:read",
        "backtest:create",
        "admin:kill_switch",
        "admin:maintenance",
        "admin:risk_multiplier",
        "admin:force_close",
    ],
    "researcher": [
        "trading:read",
        "sandbox:read",
        "sandbox:create",
        "strategy:read",
        "risk:read",
        "audit:read",
        "agents:read",
        "alerts:read",
        "backtest:read",
        "backtest:create",
        "evaluation:read",
        "features:read",
    ],
    "viewer": [
        "trading:read",
        "strategy:read",
        "risk:read",
        "agents:read",
        "alerts:read",
    ],
}
```

### 11.4 API Security

- All external endpoints behind HTTPS (TLS 1.3)
- Rate limiting per IP and per user
- Request size limits
- CORS restricted to dashboard origin
- CSRF protection for state-changing operations
- Input validation on all endpoints (Pydantic models)
- SQL injection prevention (parameterized queries via SQLAlchemy ORM)
- No raw SQL in application code (exception: pre-tested migration scripts)

### 11.5 Exchange API Security

- API keys stored in Vault or equivalent
- Keys have **withdrawal disabled** — trading only
- IP whitelist on exchange side where supported
- Separate API keys per environment (paper, live)
- Key rotation every 90 days
- All exchange API calls logged (audit)

### 11.6 Data Classification

| Classification | Examples | Access | Storage |
|----------------|----------|--------|---------|
| **Secret** | Exchange API keys, JWT signing keys, DB passwords | Service accounts only, never logged | Vault / Secrets Manager |
| **Confidential** | Trading positions, P&L, strategies | Role-based, encrypted at rest | PostgreSQL (encrypted volume) |
| **Internal** | Feature values, market data, agent decisions | All authenticated users | PostgreSQL, Redis |
| **Public** | Market data (from exchanges), system health | Unauthenticated health endpoint only | N/A |

---

## 12. Monorepo Structure Proposal

### 12.1 Directory Layout

```
agentic-trading-platform/
├── docs/
│   ├── architecture/           # This document and related design docs
│   ├── runbooks/               # Operational runbooks
│   ├── api/                    # OpenAPI specs
│   └── decisions/              # ADRs (Architecture Decision Records)
│
├── packages/                   # Shared internal libraries
│   ├── platform-events/        # Event schemas, serialization, NATS helpers
│   │   ├── src/
│   │   │   ├── schemas/        # Pydantic models for all events
│   │   │   ├── bus.py          # NATS JetStream client wrapper
│   │   │   ├── envelope.py     # EventEnvelope class
│   │   │   └── testing.py      # Mock event bus for tests
│   │   ├── tests/
│   │   └── pyproject.toml
│   │
│   ├── platform-models/        # Shared domain types
│   │   ├── src/
│   │   │   ├── asset.py
│   │   │   ├── candle.py
│   │   │   ├── order.py
│   │   │   ├── position.py
│   │   │   ├── portfolio.py
│   │   │   └── strategy.py
│   │   ├── tests/
│   │   └── pyproject.toml
│   │
│   ├── platform-risk/          # Risk check definitions, types
│   │   ├── src/
│   │   ├── tests/
│   │   └── pyproject.toml
│   │
│   ├── platform-config/        # Config loading, env management
│   │   ├── src/
│   │   ├── tests/
│   │   └── pyproject.toml
│   │
│   ├── platform-observability/ # Prometheus helpers, structured logging
│   │   ├── src/
│   │   ├── tests/
│   │   └── pyproject.toml
│   │
│   └── platform-testing/       # Test fixtures, factories, shared test utils
│       ├── src/
│       ├── tests/
│       └── pyproject.toml
│
├── services/                   # Individual microservices
│   ├── market-data-svc/
│   │   ├── src/
│   │   │   ├── adapters/       # Exchange-specific adapters (Binance, Bybit, etc.)
│   │   │   ├── normalizer.py
│   │   │   ├── publisher.py
│   │   │   └── main.py
│   │   ├── tests/
│   │   ├── Dockerfile
│   │   ├── pyproject.toml
│   │   └── alembic/            # DB migrations (if applicable)
│   │
│   ├── feature-engine-svc/
│   │   ├── src/
│   │   │   ├── indicators/     # Technical indicator implementations
│   │   │   ├── features/       # Feature definitions
│   │   │   ├── store.py        # Feature store (Redis + PG)
│   │   │   └── main.py
│   │   ├── tests/
│   │   ├── Dockerfile
│   │   └── pyproject.toml
│   │
│   ├── regime-agent/
│   ├── strategy-decision-agent/
│   ├── position-sizing-agent/
│   ├── risk-engine-svc/
│   ├── live-execution-svc/
│   ├── paper-execution-svc/
│   ├── backtest-engine-svc/
│   ├── evaluation-svc/
│   ├── learning-agent/
│   ├── strategy-registry-svc/
│   ├── promotion-svc/
│   ├── audit-svc/
│   ├── notification-svc/
│   └── api-gateway/
│       ├── src/
│       │   ├── routes/         # FastAPI route modules
│       │   ├── middleware/     # Auth, CORS, rate limiting
│       │   ├── ws/             # WebSocket handlers
│       │   └── main.py
│       ├── tests/
│       ├── Dockerfile
│       └── pyproject.toml
│
├── dashboard/                  # React + TypeScript frontend
│   ├── src/
│   │   ├── components/
│   │   ├── pages/
│   │   ├── hooks/
│   │   ├── stores/             # Zustand or Redux Toolkit
│   │   ├── api/                # API client, WebSocket client
│   │   ├── types/              # TypeScript types (generated from OpenAPI)
│   │   └── App.tsx
│   ├── public/
│   ├── package.json
│   ├── tsconfig.json
│   ├── vite.config.ts
│   └── Dockerfile
│
├── infra/                      # Infrastructure as Code
│   ├── docker/
│   │   └── docker-compose.yml  # Local development
│   ├── k8s/
│   │   ├── base/               # Kustomize base manifests
│   │   ├── overlays/
│   │   │   ├── dev/
│   │   │   ├── staging/
│   │   │   └── prod/
│   │   └── kustomization.yaml
│   ├── terraform/              # Cloud infra (optional)
│   └── monitoring/
│       ├── prometheus/
│       │   └── rules/          # Alert rules
│       └── grafana/
│           └── dashboards/     # Pre-built dashboards as JSON
│
├── scripts/
│   ├── setup-dev.sh            # One-command dev environment setup
│   ├── run-tests.sh            # Run all tests
│   ├── seed-data.sh            # Seed historical data for development
│   └── generate-types.sh       # Generate TS types from OpenAPI
│
├── migrations/                 # Shared Alembic config
│   ├── alembic.ini
│   └── versions/               # Or per-service in services/*/alembic/
│
├── pyproject.toml              # Root workspace config (uv/poetry workspace)
├── Makefile                    # Common commands
├── .github/
│   └── workflows/
│       ├── ci.yml              # Lint, test, type-check
│       ├── build.yml           # Docker image builds
│       └── deploy.yml          # Deployment pipeline
└── CLAUDE.md                   # Project-specific Claude Code instructions
```

### 12.2 Dependency Management

**Python:** Use **uv** (fast, supports workspaces) with workspace configuration:

```toml
# Root pyproject.toml
[project]
name = "agentic-trading-platform"
version = "0.1.0"

[tool.uv.workspace]
members = [
    "packages/*",
    "services/*",
]
```

Each service depends on shared packages via workspace references:
```toml
# services/risk-engine-svc/pyproject.toml
[project]
dependencies = [
    "platform-events",
    "platform-models",
    "platform-risk",
    "platform-config",
    "platform-observability",
    "fastapi>=0.115",
    "sqlalchemy>=2.0",
    "nats-py>=2.9",
]
```

### 12.3 CI Pipeline

```
Push to any branch:
  ├── Lint (ruff check)
  ├── Format (ruff format --check)
  ├── Type check (mypy --strict)
  ├── Unit tests (pytest, per service)
  ├── Integration tests (pytest, with test containers)
  ├── Schema compatibility check (platform-events)
  └── Dashboard: lint + type-check + unit tests

Push to main:
  ├── All of the above
  ├── Build Docker images
  ├── E2E tests (docker-compose based)
  └── Deploy to staging (auto)

Tag release:
  └── Deploy to production (manual approval gate)
```
