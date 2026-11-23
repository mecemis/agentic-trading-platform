# Architecture Documentation

## Document Index

| File | Sections | Contents |
|------|----------|----------|
| [00-system-architecture.md](./00-system-architecture.md) | 1-3 | System overview, service responsibility map, agent interaction model |
| [01-events-and-data.md](./01-events-and-data.md) | 4-6 | Event-driven workflow, event taxonomy/schemas, database schema |
| [02-strategy-sandbox-governance.md](./02-strategy-sandbox-governance.md) | 7-9 | Strategy registry/promotion, sandbox/learning, safety/governance |
| [03-dashboard-security-repo.md](./03-dashboard-security-repo.md) | 10-12 | Dashboard IA, security/access control, monorepo structure |
| [04-roadmap-and-analysis.md](./04-roadmap-and-analysis.md) | 13-15 | Implementation roadmap, gap analysis, MVP scope |
| [05-observability-addendum.md](./05-observability-addendum.md) | Addendum | Trading-specific metrics, Grafana dashboards, alert runbooks |
| [06-critical-review.md](./06-critical-review.md) | Review | Self-critique: 30+ gaps found, architectural patches for each |
| [07-refined-summary.md](./07-refined-summary.md) | Summary | What was weak, what changed, what's out of scope, refined service map |
| [**08-portfolio-trading-extension.md**](./08-portfolio-trading-extension.md) | **Extension** | **Portfolio trading: multi-position, allocation, hedges, pairs, market-neutral** |

## Status

- **Version:** 0.3.0
- **Date:** 2026-04-12
- **Phase:** Design — Pre-Implementation (Portfolio Extension)

## Quick Reference

- **Next step:** Phase 0 — Initialize monorepo + Clock abstraction + multi-position schema
- **MVP boundary:** Phases 0-5 (~18 weeks) — full paper trading platform with basic portfolio awareness
- **Live trading:** Phase 7 (~week 23)
- **Hedging:** Phase 7 (with live trading)
- **Pair trading / market-neutral:** Phase 8 (Scale)
- **Services:** 20 (18 from v0.2 + capital-allocation-agent + hedge-overlay-agent)
- **Key invariants:**
  - AI agents are advisory, never executive
  - Risk engine is synchronous and blocking (two-tier: per-intent + portfolio composition)
  - Live and paper events use different NATS subjects
  - All critical event publications use the outbox pattern
  - Clock abstraction is mandatory
  - Positions tracked per (environment, symbol, strategy) — not per (environment, symbol)
  - Capital allocation constrains position sizing — allocation budget is a ceiling
  - Hedge overlay cannot create net-short portfolio without operator approval
  - Trade groups (pairs, hedges) are evaluated atomically by the risk engine
