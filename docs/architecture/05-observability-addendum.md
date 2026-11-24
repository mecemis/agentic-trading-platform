## Addendum: Trading-Specific Observability

### Custom Prometheus Metrics

Beyond standard infrastructure metrics (CPU, memory, request latency), the platform must track trading-specific metrics:

| Metric | Type | Labels | Source |
|--------|------|--------|--------|
| `order_submit_to_ack_seconds` | Histogram | exchange, symbol | live-execution-svc |
| `order_submit_to_fill_seconds` | Histogram | exchange, symbol, order_type | live-execution-svc |
| `order_fill_rate` | Gauge | exchange, strategy | live-execution-svc |
| `order_slippage_bps` | Histogram | exchange, symbol, direction | live-execution-svc |
| `risk_check_duration_seconds` | Histogram | check_type | risk-engine-svc |
| `risk_utilization_ratio` | Gauge | dimension (gross, net, per_asset) | risk-engine-svc |
| `risk_rejection_total` | Counter | reason | risk-engine-svc |
| `signal_chain_latency_seconds` | Histogram | stage (feature, regime, strategy, sizing, risk) | per agent |
| `feature_staleness_seconds` | Gauge | symbol, feature_set | feature-engine-svc |
| `feature_computation_errors_total` | Counter | symbol, error_type | feature-engine-svc |
| `regime_detection_confidence` | Gauge | symbol, regime | regime-agent |
| `event_bus_consumer_lag` | Gauge | consumer, stream | NATS exporter |
| `event_bus_dlq_depth` | Gauge | stream | NATS exporter |
| `agent_heartbeat_age_seconds` | Gauge | agent | per agent |
| `strategy_sharpe_rolling_7d` | Gauge | strategy, environment | evaluation-svc |
| `strategy_drawdown_current` | Gauge | strategy, environment | evaluation-svc |
| `portfolio_equity` | Gauge | environment | portfolio state |
| `portfolio_drawdown_from_peak` | Gauge | environment | portfolio state |
| `exchange_api_latency_seconds` | Histogram | exchange, endpoint | market-data-svc |
| `exchange_api_error_rate` | Gauge | exchange | market-data-svc |
| `exchange_rate_limit_remaining` | Gauge | exchange | market-data-svc |

### Grafana Dashboards (Pre-Built)

1. **Platform Overview** — equity curve, active positions, daily PnL, risk utilization gauge, agent health grid
2. **Execution Quality** — order latency distribution, fill rate, slippage tracking, exchange comparison
3. **Strategy Performance** — per-strategy rolling Sharpe, drawdown, trade count, regime breakdown
4. **Risk Monitor** — utilization vs limits, rejection rate, near-miss frequency, drawdown trajectory
5. **Agent Health** — heartbeat status, processing latency, error rates, queue lag
6. **Event Bus** — message throughput, consumer lag, DLQ depth, redelivery rate
7. **Exchange Connectivity** — API latency, error rate, rate limit utilization, WebSocket status

### Structured Logging

All services use structured JSON logging with these standard fields:

```json
{
  "timestamp": "2026-04-11T12:00:00.000Z",
  "level": "info",
  "service": "risk-engine-svc",
  "trace_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
  "environment": "live",
  "message": "Trade intent rejected",
  "extra": {
    "symbol": "BTC-USDT",
    "strategy_id": "momentum-v2",
    "rejection_reason": "max_daily_loss_exceeded",
    "daily_loss_pct": -4.8,
    "threshold_pct": -5.0
  }
}
```

### Alert Definitions Require Runbooks

Every alert rule must include a `runbook_url` annotation pointing to a runbook in `docs/runbooks/`. An alert without a runbook is a CI failure.

```yaml
# Example Prometheus alert rule
- alert: RiskEngineUnreachable
  expr: up{job="risk-engine-svc"} == 0
  for: 30s
  labels:
    severity: critical
  annotations:
    summary: "Risk engine is unreachable"
    runbook_url: "https://github.com/your-org/agentic-trading-platform/blob/main/docs/runbooks/risk-engine-down.md"
```

### Performance Notes on Risk Engine Timeout

The research analysis suggests a 200ms hard timeout for the risk engine (tighter than the initial 500ms design). This is feasible IF:

1. Risk state is pre-cached in Redis (not computed on-demand from PG)
2. Risk checks are simple threshold comparisons (no heavy computation in the hot path)
3. Portfolio-level analytics (VaR, correlation) are pre-computed by a background job

**Recommendation:** Set the timeout to 200ms in production, 500ms in development. If the risk engine is doing its job (reading pre-computed state from Redis), 200ms is generous. If it's consistently slow, that's a signal that risk state caching needs improvement, not that the timeout should be raised.
