# Crypto Trading Platform — System Architecture Document

**Version:** 0.1.0-draft
**Date:** 2026-04-11
**Status:** Design Phase — Pre-Implementation

---

## Table of Contents

1. [System Architecture Overview](#1-system-architecture-overview)
2. [Service Responsibility Map](#2-service-responsibility-map)
3. [Agent Interaction and Handoff Model](#3-agent-interaction-and-handoff-model)
4. [Event-Driven Workflow Design](#4-event-driven-workflow-design)
5. [Event Taxonomy and Schema Proposal](#5-event-taxonomy-and-schema-proposal)
6. [Data Model / Database Schema Proposal](#6-data-model--database-schema-proposal)
7. [Strategy Registry and Promotion Workflow](#7-strategy-registry-and-promotion-workflow)
8. [Sandbox and Learning Architecture](#8-sandbox-and-learning-architecture)
9. [Safety and Governance Model](#9-safety-and-governance-model)
10. [Dashboard Information Architecture](#10-dashboard-information-architecture)
11. [Security and Access Control Design](#11-security-and-access-control-design)
12. [Monorepo Structure Proposal](#12-monorepo-structure-proposal)
13. [Phase-by-Phase Implementation Roadmap](#13-phase-by-phase-implementation-roadmap)
14. [Missing Pieces, Weak Assumptions, and Recommendations](#14-missing-pieces-weak-assumptions-and-recommendations)
15. [MVP Scope vs Later Phases](#15-mvp-scope-vs-later-phases)

---

## 1. System Architecture Overview

### 1.1 Design Philosophy

This is an **event-driven, microservice-oriented** platform where each service has a single domain responsibility. Services communicate primarily through an event bus (NATS JetStream), with synchronous RPC reserved only for cases where a blocking response is required (risk approval, admin commands).

**Key architectural invariants:**

- **AI is advisory, never executive.** AI agents analyze, classify, rank, and propose. They never bypass deterministic gates or directly execute live trades.
- **The Risk Engine is synchronous and blocking.** Every live trade intent must pass through the deterministic risk engine via a synchronous call. This is the one place where we deliberately break the async-first pattern because safety requires it.
- **Paper and live share the same code path.** Strategy code, feature engineering, and signal generation are identical for paper and live. Only the execution adapter differs. This eliminates a class of bugs where paper results don't reproduce live.
- **Event replay is a first-class capability.** The event bus must support replay from arbitrary offsets. Backtesting replays historical events through the same pipeline as live, with a clock abstraction.
- **Every decision is auditable.** All state transitions, approvals, rejections, overrides, and config changes produce audit events.

### 1.2 High-Level Architecture

```
                                 +-----------------+
                                 |   Admin / CLI   |
                                 |   Dashboard UI  |
                                 +--------+--------+
                                          |
                                    REST / WebSocket
                                          |
                                 +--------v--------+
                                 |   API Gateway    |
                                 |  (FastAPI BFF)   |
                                 +--------+--------+
                                          |
              +---------------------------+---------------------------+
              |                           |                           |
    +---------v---------+     +-----------v-----------+    +----------v----------+
    |  Control Plane    |     |     Query Service     |    |  WebSocket Push     |
    |  (Admin API)      |     |  (Read-optimized)     |    |  (Real-time feeds)  |
    +-------------------+     +-----------------------+    +---------------------+
              |                           |
              |    +----------------------+----------------------+
              |    |                      |                      |
    +---------v----v------+    +----------v----------+   +-------v---------+
    |                     |    |                     |   |                 |
    |   NATS JetStream    <---->   Redis             |   |  PostgreSQL     |
    |   (Event Bus)       |    |   (Cache/State)     |   |  (Persistence)  |
    |                     |    |                     |   |                 |
    +---+---+---+---+----+    +---------------------+   +-----------------+
        |   |   |   |
        |   |   |   +-----------------------------------------------+
        |   |   +----------------------------+                      |
        |   +--------------+                 |                      |
        |                  |                 |                      |
+-------v-------+  +------v------+  +-------v-------+  +-----------v-----------+
| Market Data   |  | Feature     |  | Regime        |  | Strategy Decision     |
| Service       |  | Engineering |  | Agent         |  | Agent                 |
+---------------+  +-------------+  +---------------+  +-----------------------+
                                                                    |
                                                            +-------v-------+
                                                            | Position      |
                                                            | Sizing Agent  |
                                                            +-------+-------+
                                                                    |
                                                     +--------------v--------------+
                                                     |   RISK ENGINE (sync gate)   |
                                                     +--------------+--------------+
                                                                    |
                                              +---------------------+---------------------+
                                              |                                           |
                                    +---------v---------+                       +---------v---------+
                                    | Live Execution    |                       | Paper/Sandbox     |
                                    | Service           |                       | Execution Service |
                                    +-------------------+                       +-------------------+

    +-------------------+   +-------------------+   +-------------------+   +-------------------+
    | Evaluation        |   | Learning /        |   | Strategy          |   | Audit /           |
    | Service           |   | Evolution Agent   |   | Registry          |   | Governance        |
    +-------------------+   +-------------------+   +-------------------+   +-------------------+

    +-------------------+   +-------------------+
    | Notification /    |   | Backtesting /     |
    | Incident Service  |   | Replay Engine     |
    +-------------------+   +-------------------+
```

### 1.3 Why NATS JetStream over Kafka

| Concern | Kafka | NATS JetStream | Decision |
|---------|-------|----------------|----------|
| Operational complexity | High (ZooKeeper/KRaft, partition mgmt) | Low (single binary, embedded) | NATS wins |
| Replay / persistence | Excellent | Good (stream replay, retention policies) | Both adequate |
| Ordering | Per-partition | Per-subject (with consumer config) | Both adequate |
| Latency | ~2-5ms p99 | ~0.5-1ms p99 | NATS wins |
| Python ecosystem | confluent-kafka (C binding, solid) | nats-py (pure Python, good) | Both adequate |
| Throughput ceiling | Higher (millions/s) | Lower but sufficient (100K+/s) | Kafka wins, irrelevant at our scale |
| K8s deployment | Strimzi operator, complex | Helm chart, simple | NATS wins |

**Decision: NATS JetStream.** We don't need Kafka-scale throughput. We need low latency, replay, and operational simplicity. NATS JetStream gives us persistent streams with replay, per-subject ordering, and dramatically simpler ops. If we ever hit scale limits, the event interface is abstract enough to swap.

**Caveat:** If the team already has Kafka expertise and infrastructure, Kafka is fine. This is a "both work" decision, not a "Kafka is wrong" decision.

### 1.4 Deployment Topology

```
Production:
  - Kubernetes cluster (3+ nodes)
  - Each service = 1 Deployment + HPA
  - NATS JetStream cluster (3 nodes)
  - PostgreSQL (managed: CloudSQL / RDS / Supabase)
  - Redis Cluster (managed)
  - Prometheus + Grafana (monitoring namespace)
  - Dashboard: static React build served by nginx ingress

Development:
  - docker-compose with all services
  - Single NATS, single Postgres, single Redis
  - Hot-reload for Python services
  - Vite dev server for dashboard
```

---

## 2. Service Responsibility Map

### 2.1 Services Overview

| # | Service | Type | Responsibility | Communicates Via |
|---|---------|------|----------------|------------------|
| 1 | **market-data-svc** | Infrastructure | Ingest, normalize, publish market data | Publishes to NATS |
| 2 | **feature-engine-svc** | Computation | Compute features from raw data, maintain feature store | Consumes NATS, writes Redis + PG |
| 3 | **regime-agent** | AI Agent | Detect market regime per asset and global | Consumes NATS, publishes regime events |
| 4 | **strategy-decision-agent** | AI Agent | Select strategy family + parameters | Consumes regime + features, publishes signal intents |
| 5 | **position-sizing-agent** | AI Agent | Size positions given portfolio state + risk budget | Consumes signal intents, publishes sized intents |
| 6 | **risk-engine-svc** | Deterministic Gate | Approve/reject/modify trade intents | **Sync RPC** (gRPC or HTTP) — blocking |
| 7 | **live-execution-svc** | Infrastructure | Execute approved orders on exchanges | Consumes approved intents, manages order lifecycle |
| 8 | **paper-execution-svc** | Infrastructure | Simulate execution with real data, fake balances | Same interface as live, swappable adapter |
| 9 | **backtest-engine-svc** | Computation | Replay historical data through pipeline | Orchestrates replay, writes results to PG |
| 10 | **evaluation-svc** | Analytics | Score strategy/agent performance | Reads PG, publishes evaluation events |
| 11 | **learning-agent** | AI Agent | Tune parameters, rank strategies, propose candidates | Consumes evaluations, writes to strategy registry |
| 12 | **strategy-registry-svc** | Data Service | Version and store strategies, features, models | CRUD API + event notifications |
| 13 | **promotion-svc** | Workflow | Enforce promotion gates and approval flow | Consumes evaluations, exposes approval API |
| 14 | **audit-svc** | Infrastructure | Immutable log of all decisions and actions | Consumes all events, writes append-only to PG |
| 15 | **notification-svc** | Infrastructure | Alerts, incidents, escalations | Consumes alert-worthy events, sends to Slack/email/PagerDuty |
| 16 | **api-gateway** | Infrastructure | BFF for dashboard, auth, rate limiting | HTTP/WS, proxies to internal services |

### 2.2 Service Boundary Rules

1. **No service directly calls another service's database.** Each service owns its data. Cross-service data access goes through APIs or events.
2. **The risk engine is the ONLY synchronous inter-service call in the trading hot path.** Everything else is event-driven.
3. **Shared libraries, not shared services.** Common concerns (event schemas, domain types, utils) live in shared packages within the monorepo, not in shared microservices.
4. **Each service has its own Alembic migration chain.** Services may share a PostgreSQL instance (separate schemas) or use separate databases — this is a deployment decision, not an architectural one.

### 2.3 Shared Libraries (Internal Packages)

| Package | Contents |
|---------|----------|
| `platform-events` | Event schemas, serialization, NATS helpers |
| `platform-models` | Shared domain types (Asset, Candle, Signal, Order, etc.) |
| `platform-risk-types` | Risk check definitions, risk budget types |
| `platform-testing` | Test fixtures, market data factories, mock event bus |
| `platform-config` | Configuration loading, environment management |
| `platform-observability` | Prometheus metrics helpers, structured logging |

---

## 3. Agent Interaction and Handoff Model

### 3.1 Agent vs Service Distinction

A **service** is infrastructure — it ingests, stores, computes, or executes. It has no opinion.
An **agent** is a decision-maker — it classifies, selects, sizes, or proposes. It has a model (ML, rule-based, or hybrid).

Both are deployed as services, but agents have additional governance:
- Agents have **versioned decision logic** tracked in the strategy registry
- Agents produce **explainability payloads** with every decision
- Agents can be **A/B tested** (multiple versions consuming the same inputs, only one forwarding decisions)
- Agents are subject to **promotion gates** before influencing live trading

### 3.2 Agent Pipeline (The "Signal Chain")

The core trading pipeline is a sequential chain with parallel fan-out at specific points:

```
Market Data
    |
    v
Feature Engineering ──────> Feature Store (Redis + PG)
    |
    v
Regime Detection ─────────> regime.detected event
    |                            |
    v                            v
Strategy Decision ←── reads regime + features
    |
    v
Signal Intent ────────────> signal.intent.created event
    |
    v
Position Sizing ←──── reads portfolio state, risk budget
    |
    v
Sized Trade Intent ───────> trade.intent.sized event
    |
    v
Risk Engine (SYNC) ───────> trade.intent.approved OR trade.intent.rejected
    |
    v
Execution (Live or Paper)
    |
    v
Order State Events ───────> order.created, order.filled, order.cancelled, etc.
    |
    v
Portfolio Update ─────────> portfolio.updated event
    |
    v
Evaluation (async) ──────> strategy.evaluation.completed event
    |
    v
Learning (async) ─────────> strategy.candidate.proposed event
```

### 3.3 Agent Coordination Pattern: Choreography with Guardrails

We use **choreography** (each agent reacts to events), NOT orchestration (no central coordinator). Reasons:

1. **Loose coupling.** Agents evolve independently.
2. **Replay-friendly.** Replaying events through choreographed agents is natural; orchestrator state machines are harder to replay.
3. **Failure isolation.** One agent failing doesn't block others (except risk engine, which is intentionally blocking).

**Guardrails on choreography:**

- **Timeout monitors.** A watchdog service detects if the signal chain stalls (e.g., feature engineering fires but regime agent doesn't respond within X seconds). Publishes `pipeline.stall.detected` event.
- **Idempotency.** Every agent must handle duplicate events safely. Events carry unique IDs and agents track processed IDs.
- **Dead letter subjects.** Failed event processing goes to dead-letter subjects for investigation.
- **Circuit breakers.** If an agent fails repeatedly, it's circuit-broken and a `agent.circuit_breaker.open` event fires.

### 3.4 Agent Decision Explainability

Every agent decision must include an `explanation` payload:

```python
@dataclass
class AgentDecision:
    agent_id: str
    agent_version: str
    timestamp: datetime
    decision_type: str  # e.g. "regime_classification", "strategy_selection"
    decision_value: dict  # the actual decision
    confidence: float  # 0.0 - 1.0
    inputs_summary: dict  # key inputs that drove the decision
    explanation: str  # human-readable reasoning
    alternatives_considered: list[dict]  # what else was considered and why rejected
    trace_id: str  # correlation ID for the full signal chain
```

This payload is:
- Published with the decision event
- Stored by the audit service
- Displayed on the dashboard
- Used by the evaluation service to correlate decisions with outcomes

### 3.5 Conflict Resolution

When agents produce conflicting signals (e.g., regime agent says "risk-off" but strategy agent proposes an aggressive entry):

1. **Regime agent has veto power.** If regime is "risk-off" or "extreme-volatility", the strategy decision agent must respect regime-specific constraints defined in the strategy config.
2. **Risk engine is the final arbiter.** Even if agents agree, the risk engine independently evaluates against hard limits.
3. **No voting or consensus.** The pipeline is sequential, not democratic. Each agent refines the previous agent's output.
