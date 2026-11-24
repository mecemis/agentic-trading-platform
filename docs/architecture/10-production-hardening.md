# 10 — Production Hardening

**Architecture version:** 0.5.0
**Status:** Phase D — Hardening libraries in place, progressive service rollout

---

## 1. Purpose

Phase C delivered the evaluation/sandbox/learning subsystems but the platform
was still scaffold-grade: no auth, no rate limiting, no standard health
contract, no idempotency, no CI/CD. This document describes the Phase D
hardening work — what is implemented, how it is wired, what is still
missing, and the checklist that must be satisfied before the platform is
allowed to touch the live environment.

Everything in this document is in service of one outcome: **if any single
component fails, the platform degrades safely rather than producing
incorrect trades or leaking capital**.

---

## 2. What changed in Phase D

### 2.1 New shared libraries

| Library | Purpose |
|---------|---------|
| `libs/platform-security` | JWT auth, RBAC, API key hashing, audit builder, rate limiter |
| `libs/platform-reliability` | Idempotency store, async retry, circuit breaker, freshness guard |
| `libs/platform-observability` *(enhanced)* | Correlation ID middleware, health/readiness/startup endpoints, production metrics |

### 2.2 New infrastructure

| Artifact | Purpose |
|----------|---------|
| `.github/workflows/ci.yml` | Lint + typecheck + tests + coverage floor + security scans + docker smoke build |
| `.github/workflows/release.yml` | Tagged releases build/push signed images with provenance + SBOM to GHCR |
| `infrastructure/docker/Dockerfile.service` | Multi-stage Python image, non-root, tini PID 1, healthcheck baked in |
| `infrastructure/k8s/helm/agentic-trading-platform/` | Chart producing Deployment + Service + PDB + HPA + NetworkPolicy per enabled service |

### 2.3 API gateway exemplar

The api-gateway is the first service wired end-to-end with the new libraries
(`apps/api-gateway/src/api_gateway/main.py`):

- Correlation ID middleware → every log line and outbound call carries the ID
- Per-IP sliding-window rate limiter
- HTTP request + duration metrics
- `/health`, `/ready`, `/startup` via `HealthRegistry`
- `auth_required` toggle surfaced in `ApiGatewaySettings`

All other services follow the same pattern when onboarded.

---

## 3. Security model

### 3.1 Authentication — JWT bearer tokens

- `SECURITY_JWT_*` env prefix; symmetric HS256 in dev, asymmetric RS256 in
  staging/prod so only the auth issuer holds the signing key.
- Tokens carry `sub`, `iss`, `aud`, `exp`, `iat`, `nbf`, `roles`, `scopes`,
  `env`, `jti`. PII is explicitly excluded.
- `require_authenticated(settings)` is a FastAPI dependency factory that
  translates PyJWT errors into RFC-7235 compliant 401 responses.

### 3.2 Authorization — RBAC with compile-time mapping

Roles are a `StrEnum`, permissions are a `StrEnum`, and the role→permission
mapping is a module-level frozen dict. Adding or elevating a role is a
deliberate PR, not a runtime config toggle — this is a guardrail, not a
limitation. See `platform_security/rbac.py`.

| Role     | Typical holder               | Gets                                        |
|----------|------------------------------|---------------------------------------------|
| viewer   | Read-only dashboard users    | read:dashboard, read:trades, read:strategies |
| analyst  | Research desk                | + read:audit, propose:strategy               |
| operator | Trading ops                  | + promote, approve, retire, kill_switch, allocate, hedge |
| admin    | Platform on-call + SRE       | *all permissions*                            |
| service  | Inter-service machine tokens | publish_intent, consume_events               |

Services request **permissions**, not roles — `require_scopes(
Permission.ACTIVATE_KILL_SWITCH, ...)`. The dependency verifies via
`has_permission(roles, permission)` so an admin token always satisfies any
scope and a service token cannot silently escalate to operator-tier
actions.

### 3.3 Secret management

- No secrets in code, no secrets in container images. All secrets injected
  via `envFrom: secretRef` in the Helm chart (`values.yaml → secrets:`).
- Production deployments must use `external-secrets` or `sealed-secrets`
  to source from Vault/AWS Secrets Manager/GCP SM. **Raw Kubernetes
  Secrets must not be committed.**
- `SECURITY_JWT_PRIVATE_KEY` lives only on the auth issuer pod. Every other
  service receives `SECURITY_JWT_PUBLIC_KEY` — so a full compromise of any
  non-issuer service cannot forge tokens.
- Exchange API keys for `live-execution-svc` must be sourced from a separate
  secret (`agentic-trading-platform-exchange-keys`) with independent rotation.

### 3.4 Audit trail

`platform_security.audit.build_audit_entry()` is the canonical way to
produce audit records. Every operator-facing action must:

1. Build an `AuditEntry` including `before` and `after` snapshots.
2. Emit via the service's `AuditLogger` (writes to NATS subject
   `audit.events.*` + structured log line).
3. The audit-svc persists the event to the `audit.events` append-only
   table (migration `0001_audit_schema`).

The audit table has no `UPDATE` or `DELETE` permissions granted to any
service role — it is append-only at the database level, not merely by
convention.

### 3.5 Rate limiting

`InMemoryRateLimiter` implements a sliding-window per-process limiter. It
is enough for a single gateway pod; behind the load balancer, rate limits
should be redistributed via Redis INCR+TTL backing the same interface —
the gateway imports the limiter through the `RateLimiter` protocol so this
swap is one line.

---

## 4. Reliability patterns

### 4.1 Idempotency

`IdempotencyStore` is a narrow Protocol with three methods:
`reserve(key, ttl)`, `store_result(key, result)`, `get_result(key)`.

| Producer           | Idempotency key                                               |
|--------------------|---------------------------------------------------------------|
| Order submission   | `client_order_id` (stable across retries)                     |
| Risk check         | `intent_id`                                                   |
| Strategy signal    | `signal_id` (UUIDv7)                                          |
| Webhook handler    | `request_id` header                                           |

In-memory implementation is fine for tests; production uses a Redis
backing that honours the same contract. **Any consumer of the NATS
execution stream must call `reserve(event_id)` before processing.**

### 4.2 Retry policy

`retry_async(operation, policy=RetryPolicy(...))` — default is 3 attempts,
100ms initial delay, exponential with 10% jitter, cap 2s. Retries are only
safe when the operation is **idempotent**; callers that need at-most-once
semantics must set `max_attempts=1`.

### 4.3 Circuit breaker

`CircuitBreaker(name, failure_threshold, reset_timeout)` is instance-scoped
per remote dependency. The risk engine client, exchange adapter, and
feature cache lookup should each own their own breaker — one breaker per
failure domain is the rule.

States: CLOSED → OPEN on N consecutive failures → HALF_OPEN after
`reset_timeout` → one probe → CLOSED on success or OPEN on failure.

### 4.4 Stale data guard

`FreshnessGuard(label, max_age_seconds)` enforces the fail-closed
invariant: no acting on stale features or market data. Recommended
budgets:

| Data source    | Budget |
|----------------|--------|
| Spot price     | 5 s    |
| Features (1m)  | 90 s   |
| Regime flag    | 5 min  |
| Strategy eval  | 1 hour |

If any guard throws `StaleDataError`, the service must:
1. Increment `stale_data_rejections_total`.
2. Log at WARN with `source=<label>` and `age_seconds=<value>`.
3. Return HTTP 503 (callers) or skip the signal (producers).

### 4.5 Dead-letter queue

NATS JetStream consumers must configure a DLQ subject
`dlq.<stream>.<consumer>`. The audit-svc tails every DLQ subject and
preserves the full envelope for replay. The `dead_letter_total` metric is
a first-class SLO — any non-zero rate triggers a warning.

---

## 5. Observability

### 5.1 Logging

- `structlog` with JSON renderer in prod, console renderer in dev.
- Every request binds `service`, `correlation_id`, and where applicable
  `environment`, `strategy_id`, `symbol`, `intent_id`.
- No PII, no tokens, no secret values. Ever.

### 5.2 Metrics

All metrics live in `platform_observability.metrics`. New in Phase D:

- `http_requests_total{service,method,path,status}` + duration histogram
- `auth_failures_total{service,reason}`
- `idempotency_hits_total{service,outcome}`
- `retry_attempts_total{service,operation,outcome}`
- `circuit_breaker_state{service,name}`
- `dead_letter_total{service,stream}`
- `stale_data_rejections_total{service,source}`

Plus everything from `05-observability-addendum.md` (signal chain latency,
risk rejections, slippage, portfolio drawdown, etc.).

### 5.3 Tracing / correlation

The `CorrelationIdMiddleware` binds `X-Correlation-ID` to structlog
contextvars at the edge. `bind_to_outgoing_headers()` propagates it into
httpx calls. Grafana Loki dashboards are configured to deep-link on
correlation ID so a 500 in the dashboard yields every log line across
every service for that request.

This is a lightweight stand-in for full OpenTelemetry spans. When we
adopt OTLP end-to-end (see §8 future scope), the correlation ID graduates
to `traceparent` and the middleware becomes a `TraceContextTextMapPropagator`
shim.

### 5.4 Health endpoints

Every service must register `/health`, `/ready`, `/startup` via
`register_health_endpoints(app, HealthRegistry(...))`. Orchestrators probe
these on distinct schedules:

| Endpoint   | Meaning                             | K8s probe   |
|------------|-------------------------------------|-------------|
| `/health`  | Process is alive                    | liveness    |
| `/ready`   | Every dependency is reachable       | readiness   |
| `/startup` | Initial bootstrap complete          | startup     |

A failing readiness check returns 503 so the load balancer stops routing
traffic. A failing startup check gives the service up to 150s (30
failures × 5s) to complete bootstrap before it gets killed.

---

## 6. Governance

| Control                  | Implementation                                            |
|--------------------------|-----------------------------------------------------------|
| Config versioning        | All service settings are `BaseSettings` — env-driven; Helm releases are tagged and immutable |
| Approval logging         | `AuditEntry.reason` is mandatory for all operator actions; `approved_by` required to advance candidates past SH_VALIDATED |
| Manual override audit    | Kill switch, risk override, hedge adjust all emit `AuditEntry` with `before/after` snapshots |
| Candidate lineage        | `CandidateLineage` records `parent_strategy_id`, `parent_candidate_id`, `origin`, and `mutation_description` |
| Immutable artifacts      | `CandidateArtifact` is a frozen dataclass; `advance_candidate` returns a new snapshot |

---

## 7. Testing strategy

### 7.1 Test pyramid

| Layer        | Count (Phase D target) | Tooling                     |
|--------------|------------------------|-----------------------------|
| Unit         | 500+                   | pytest, pytest-asyncio       |
| Integration  | ~120                   | pytest + docker-compose fixtures (pg, nats, redis) |
| Simulation   | ~25                    | Seed scripts that exercise full signal chain in paper env |
| Failure mode | ~15                    | Kill/partition/slow/replay tests for each reliability primitive |
| E2E          | ~10                    | Happy paths through api-gateway to paper-execution-svc |

### 7.2 Coverage gate

CI enforces ≥80% line coverage on `libs/` and `apps/` via the
`Enforce coverage floor` step in `ci.yml`. Coverage under 80% fails the
build.

### 7.3 Failure scenarios explicitly covered

The following simulation tests are mandatory before live rollout:

- Exchange disconnect during an open order — order must not be
  duplicated on reconnect (idempotency + reconciliation).
- Risk engine 503 — strategy must fail closed, no trade emitted.
- NATS restart mid-publish — outbox pattern must guarantee eventual
  delivery exactly once per consumer.
- Stale feature store — regime agent must refuse to emit a regime update.
- Runaway learning agent — bounded mutations prevent parameter drift
  outside declared bounds. *(Already covered in
  `test_learning_tuner.py::test_mutation_magnitude_bounded`.)*
- Kill switch activation — all execution services must stop emitting
  within one heartbeat interval.

---

## 8. Deployment readiness

### 8.1 Environment split

Three environments, isolated network, separate secrets, separate
database clusters:

| Env      | Trading mode | Cluster  | DB cluster | Secret store        |
|----------|-------------|----------|------------|---------------------|
| dev      | paper       | kind/minikube | local docker pg | `.env.dev` (gitignored) |
| staging  | paper + shadow | staging  | staging rds | Vault (staging mount) |
| prod     | live + paper | prod     | prod rds   | Vault (prod mount)  |

Promotion from staging to prod is a signed, tagged release. The release
workflow builds immutable images per service and tags them
`ghcr.io/<owner>/<svc>:vX.Y.Z`. Prod deployments are pinned by digest,
not tag, so `latest` drift is impossible.

### 8.2 Docker image hardening

- Multi-stage build; the runtime stage contains no compilers or package
  manager binaries.
- Non-root user (`app:app`, uid 1000).
- `readOnlyRootFilesystem: true` with a writable emptyDir at `/tmp`.
- `allowPrivilegeEscalation: false`, all capabilities dropped.
- Seccomp profile: `RuntimeDefault`.
- Tini as PID 1 for proper signal handling.
- Healthcheck baked in at image level as a safety net.

### 8.3 Kubernetes baseline

The Helm chart in `infrastructure/k8s/helm/agentic-trading-platform/` produces, for
every enabled service:

- Deployment with liveness/readiness/startup probes
- ClusterIP Service exposing http + metrics ports
- PodDisruptionBudget (minAvailable=1 for multi-replica services)
- HorizontalPodAutoscaler (optional, CPU-based by default)
- Default-deny NetworkPolicy plus explicit allow rules for intra-platform,
  DNS, and the infrastructure services (Postgres, NATS, Redis)

### 8.4 CI/CD pipeline

`ci.yml` runs on every PR and push to main:

1. **Lint** — ruff check, ruff format check, mypy, `make check-clock`
2. **Test** — pytest with Postgres/NATS/Redis services, alembic upgrade,
   coverage ≥80% gate
3. **Security** — pip-audit, bandit, gitleaks
4. **Docker smoke build** — builds 5 critical services to catch Dockerfile
   regressions without waiting for a full matrix release

`release.yml` runs on `v*.*.*` tags and builds signed images for all 20
services with SBOM + provenance attestations, pushed to GHCR.

---

## 9. Production readiness checklist

Copy this list into the release runbook. No item is optional for live.

### Security
- [ ] JWT issuer running with RS256 keypair sourced from Vault
- [ ] Every service sets `auth_required=true`
- [ ] `SECURITY_JWT_PUBLIC_KEY` injected as an env secret in all services
- [ ] Exchange API keys loaded from a separate secret with IP allowlist
- [ ] `gitleaks` CI step green on the release commit
- [ ] `bandit` and `pip-audit` reviewed; no CRITICAL/HIGH findings
- [ ] TLS termination at the ingress; no plaintext paths anywhere
- [ ] Admin routes behind `require_scopes(...)` — grep confirms no plain
      `@router.post` in admin paths

### Reliability
- [ ] Every NATS consumer calls `IdempotencyStore.reserve` before processing
- [ ] Every remote HTTP client wrapped in its own `CircuitBreaker`
- [ ] Every data consumer has a `FreshnessGuard` with an explicit budget
- [ ] DLQ subjects configured for every stream; audit-svc tails them
- [ ] Outbox pattern verified for sizing→risk→publish chain
- [ ] Kill switch activation time measured ≤1 heartbeat interval

### Observability
- [ ] All services mount `/health`, `/ready`, `/startup`
- [ ] Prometheus scraping via `prometheus.io/scrape: true` annotation
- [ ] Grafana dashboards for: risk verdicts, signal-chain latency,
      consumer lag, circuit breaker state, DLQ rate, stale data rate
- [ ] Loki collects all container logs; correlation ID deep-links work
- [ ] PagerDuty alerts wired for: breaker OPEN, DLQ non-zero, risk
      engine p99 > 200ms, reconciliation drift, missing heartbeat

### Governance
- [ ] Audit events flowing for all operator actions (dashboard, Grafana panel)
- [ ] Strategy promotion from SH_VALIDATED → APPROVED requires named
      operator approval
- [ ] Config changes gated by PR review; Helm releases tagged and signed
- [ ] Kill switch runbook published; last drill ≤30 days ago

### Deployment
- [ ] Image tags pinned by digest in prod values
- [ ] `live-execution-svc` replicas=1 until further notice
- [ ] Postgres PITR enabled; last restore drill ≤90 days ago
- [ ] NATS JetStream backed by persistent volumes with snapshots
- [ ] NetworkPolicy default-deny applied to the namespace
- [ ] Canary rollout verified in staging for 24h minimum
- [ ] Rollback plan documented and tested in staging

---

## 10. Production readiness assessment

| Capability                              | Status       |
|-----------------------------------------|--------------|
| Structured logging                       | ✅ Complete |
| Prometheus metrics                       | ✅ Complete |
| Correlation ID propagation               | ✅ Complete (HTTP); pending for NATS envelope |
| Health / readiness / startup endpoints   | ✅ Library ready; ⏳ per-service onboarding |
| JWT auth + RBAC                          | ✅ Library ready; ⏳ api-gateway wired, others pending |
| Rate limiting                            | ✅ Gateway only; distributed backing pending |
| Idempotency                              | ✅ Library ready; ⏳ consumer integration pending |
| Retry + circuit breaker                  | ✅ Library ready; ⏳ callsite adoption pending |
| Stale data guard                         | ✅ Library ready; ⏳ risk engine + agents pending |
| DLQ + reconciliation                     | ⚠️ Schema ready; runtime integration pending |
| CI — lint, test, coverage                | ✅ Complete |
| CI — security scans                      | ✅ Complete (advisory; not yet blocking) |
| Release pipeline — signed images         | ✅ Complete |
| Kubernetes Helm chart                    | ✅ Skeleton complete; per-service tuning pending |
| Secrets from Vault                       | ⚠️ Contract defined; external-secrets operator pending |
| OpenTelemetry traces                     | ❌ Not implemented — correlation ID stand-in only |
| Chaos / failure injection tests          | ⚠️ Planned, not yet written |

**Summary:** The platform has graduated from Phase C scaffold to a
hardened Phase D baseline. The shared libraries, CI, and deployment
primitives are production-grade. The gap to live is now a **rollout
problem, not a design problem** — we need to mechanically onboard every
service onto the new libraries and close the remaining integration items
below.

---

## 11. Top remaining gaps

Status snapshot as of 2026-04-26: 9 of 10 gaps closed; gap #10
(per-service deep-dive runbooks) remains partial. Each closure
links to the commit that landed it.

1. ~~**Per-service onboarding.**~~ **CLOSED 2026-04-26.** All 19
   FastAPI services now route through ``apply_standard_hardening``
   (correlation middleware, rate-limit, HTTP metrics, standard
   ``/health`` ``/ready`` ``/startup`` endpoints). Auth dependencies
   are wired per-service via ``require_scopes(...)``. The 20th app
   is the React dashboard, which sits outside this scaffold by
   design. 12 new ``test_<svc>_app_scaffolding.py`` tests pin the
   ``/health`` 200 contract for every service.
2. ~~**NATS correlation ID propagation.**~~ **CLOSED 2026-04-26.**
   The envelope schema's ``trace_id`` field is now propagated end-to-
   end. Both execution services (``live-execution-svc``,
   ``paper-execution-svc``) thread the upstream envelope's
   ``trace_id`` and ``causation_id`` (= upstream ``event_id``) into
   every emitted ``order.created`` / ``order.filled`` /
   ``order.terminal`` / ``position.updated`` / ``balance.updated``
   event. Pre-existing trace-id wiring in
   ``position-sizing-agent``, ``risk-engine-svc``, and
   ``strategy-decision-agent`` remains intact.
3. ~~**Distributed rate limit.**~~ **CLOSED 2026-04-26.**
   ``platform_security.RedisRateLimiter`` adds a Redis-backed
   sibling to ``InMemoryRateLimiter``. ``apply_standard_hardening``
   accepts an optional ``redis`` client; when provided the
   middleware uses the distributed limiter, otherwise falls back to
   the in-memory variant. Per-service ``key_prefix`` is required
   (no defensive default) so callers always pick a deliberate
   namespace. Fail-open by default — a Redis outage degrades to
   "no rate limit enforced" rather than halting traffic.
4. ~~**Idempotency callsite adoption.**~~ **CLOSED 2026-04-24.**
   Both ``live-execution-svc`` and ``paper-execution-svc`` reserve
   on the intent path using the durable ``RedisIdempotencyStore``
   (``idem:live:…`` / ``idem:paper:…`` key prefixes). Reservations
   survive process restart. The DB-level
   ``(environment, client_order_id)`` unique constraint remains the
   correctness boundary; Redis is the fast-path check and fail-open
   by default.
5. ~~**Circuit breaker adoption.**~~ **CLOSED 2026-04-26.**
   ``RiskClient`` (synchronous risk-engine HTTP) and
   ``BinanceTestnetAdapter`` (every signed exchange call) accept an
   optional ``circuit_breaker``. When OPEN, calls fast-fail with the
   appropriate fail-closed shape (``RiskResponse(verdict='rejected',
   check_name='risk_engine_circuit_open')`` for risk;
   ``BinanceTransportError("circuit open: ...")`` for the exchange).
   Production wiring constructs and injects breakers in both
   services' ``main.py``.
6. ~~**OpenTelemetry.**~~ **CLOSED 2026-04-26.**
   ``platform_observability.tracing`` provides
   ``init_tracing(service_name, app, ...)`` that wires up an OTLP
   HTTP exporter, auto-instruments FastAPI + httpx, and bridges the
   envelope's ``trace_id`` to the OTEL trace tree via SHA-256
   hashing. Opt-in via
   ``apply_standard_hardening(..., enable_tracing=True)`` so
   services without OTLP collectors don't pay the SDK import cost.
   NATS hop propagation is via the envelope's ``trace_id`` field
   (gap #2 above) — UIs grouping by ``envelope.trace_id`` attribute
   render full cross-service trees.
7. ~~**External-secrets operator.**~~ **CLOSED 2026-04-26.**
   Helm chart now ships an ``ExternalSecret`` template
   (``templates/externalsecret.yaml``) that renders one resource per
   item under ``externalSecrets.items``. Disabled by default
   (``externalSecrets.enabled: false``) so clusters without the
   operator continue to use ``kubectl create secret`` /
   sealed-secrets unchanged. Vault paths support a
   ``{environment}`` placeholder for paper/live isolation. Operator
   workflow documented in
   ``docs/runbooks/secrets-rotation.md``.
8. ~~**Chaos tests.**~~ **CLOSED 2026-04-26.** All 5 failure-
   injection scenarios (A: NATS outage; B: Postgres outage;
   C: SIGKILL+restart; D: Redis outage; E: exchange-adapter timeout)
   are automated end-to-end against Binance testnet. Each has its
   own orchestrator under ``scripts/drill_*.py`` and outcomes are
   recorded in ``docs/runbooks/drill-journal.md``. The drills caught
   four real production correctness bugs along the way (NATS
   reconnect budget, transport-error wrapping, kill_switch_push
   comment-vs-code, mirror-call retry) — all fixed in the same
   sprint. Drills are idempotent + re-runnable, suitable for CI
   rotation.
9. ~~**``live-execution-svc`` hardening review.**~~ **MOSTLY
   CLOSED 2026-04-26.** Two latent bugs surfaced by chaos drills
   (max_reconnect_attempts cap; transport-error-as-rejection) and
   six findings from a focused wiring-layer review (push-subscriber
   contradiction; mirror-call retry; eager httpx init;
   get_order_status -2013 distinction; idempotency key_prefix
   namespace; reconciliation-gate quiet-period race; close-all
   in-flight intent drain) were all fixed. Only an external security
   review of the live-trading code path remains (gated on the D5
   live-go-live milestone).
10. **Runbooks.** Kill-switch ✅, secrets rotation ✅,
    failure-injection drills (A-E) ✅, live-execution-testnet drill
    ✅. Generic service-operations playbook ✅
    (``docs/runbooks/service-operations-playbook.md``). Per-service
    deep-dive runbooks remain to be written incrementally as
    services hit production traffic — the playbook is the operator's
    entry point until each service has its own.

---

## 12. Recommended next milestones

### Milestone D1 — Onboarding sprint (2 weeks)
- Wire correlation middleware, health endpoints, and metrics into every
  one of the 20 services.
- Gate every admin route behind `require_scopes(...)`.
- Adopt idempotency on the order submission path and risk verdict handler.

### Milestone D2 — Reliability integration (2 weeks)
- Wrap risk engine client and exchange adapter in circuit breakers.
- Apply freshness guards to all data consumers.
- Implement and test the DLQ consumer in audit-svc.
- Author all failure-mode tests from §7.3.

### Milestone D3 — Observability hardening (1 week)
- Add NATS envelope `trace_id` and propagation.
- Adopt OpenTelemetry exporter; graduate correlation ID → traceparent.
- Build the Grafana dashboards listed in §9.

### Milestone D4 — Deployment readiness (1 week)
- Deploy external-secrets operator + Vault integration.
- Stand up staging cluster with the Helm chart.
- Run a 24h canary of the full signal chain in paper mode.

### Milestone D5 — Live go-live review
- Complete the §9 checklist in full.
- External security review of auth + secret handling.
- Run the kill switch drill end-to-end.
- Live rollout strictly capped at `live-execution-svc` replicas=1 with a
  named on-call operator and a signed runbook.

---

## 13. Remaining risks & limitations

| Risk | Mitigation |
|------|-----------|
| Single-process rate limiter under-enforces across gateway replicas | Swap to Redis-backed limiter before scaling gateway >1 replica |
| JWT replay within TTL window | Short TTL (30 min); ``jti`` in payload; revocation list in Redis for post-compromise revoke |
| Clock skew breaking `exp`/`iat` | NTP enforced at node level; 30s leeway in decode (future) |
| Learning agent proposing out-of-bounds values | Already bounded + tested; double-check at promotion-svc layer |
| Reconciliation drift ignored | Reconciliation-svc must page, not just log; PagerDuty hook pending |
| Exchange API key leakage via logs | Structured logger strips `api_key`/`secret` fields; audit with grep CI step |
| Partial deployment (new gateway, old risk engine) | Event schema versioning + consumer compatibility tests (future) |
| In-memory idempotency store clears on restart | Redis-backed store before any consumer runs >1 replica |
| Correlation without timing | OpenTelemetry migration in D3 |
| Helm chart not validated against a real cluster yet | Staging deploy required before prod |

---

## 14. File inventory

| File | Purpose |
|------|---------|
| `libs/platform-security/src/platform_security/auth.py` | JWT encode/decode, password hashing |
| `libs/platform-security/src/platform_security/rbac.py` | Role + Permission enums, role→permission mapping |
| `libs/platform-security/src/platform_security/dependencies.py` | FastAPI auth dependencies |
| `libs/platform-security/src/platform_security/audit.py` | `AuditEntry` builder + `AuditLogger` |
| `libs/platform-security/src/platform_security/rate_limit.py` | Sliding-window limiter |
| `libs/platform-reliability/src/platform_reliability/idempotency.py` | Idempotency store protocol + in-memory impl |
| `libs/platform-reliability/src/platform_reliability/retry.py` | `RetryPolicy` + `retry_async` |
| `libs/platform-reliability/src/platform_reliability/circuit_breaker.py` | Async circuit breaker |
| `libs/platform-reliability/src/platform_reliability/freshness.py` | `FreshnessGuard` for fail-closed on stale data |
| `libs/platform-observability/src/platform_observability/correlation.py` | Correlation ID middleware + helpers |
| `libs/platform-observability/src/platform_observability/health.py` | `HealthRegistry` + endpoint registration |
| `libs/platform-observability/src/platform_observability/metrics.py` | Production metrics (new in Phase D) |
| `.github/workflows/ci.yml` | Lint, test, security, docker smoke |
| `.github/workflows/release.yml` | Signed multi-service release |
| `infrastructure/docker/Dockerfile.service` | Hardened multi-stage image |
| `infrastructure/k8s/helm/agentic-trading-platform/Chart.yaml` | Helm chart root |
| `infrastructure/k8s/helm/agentic-trading-platform/values.yaml` | Service catalogue + defaults |
| `infrastructure/k8s/helm/agentic-trading-platform/templates/deployment.yaml` | Per-service Deployment + Service + PDB + HPA |
| `infrastructure/k8s/helm/agentic-trading-platform/templates/networkpolicy.yaml` | Default-deny + explicit allow rules |
| `tests/unit/libs/test_platform_security.py` | Unit tests for auth, RBAC, rate limiter |
| `tests/unit/libs/test_platform_reliability.py` | Unit tests for idempotency, retry, breaker, freshness |
| `tests/unit/libs/test_platform_observability.py` | Unit tests for correlation + health |
| `apps/api-gateway/src/api_gateway/main.py` | Exemplar integration |
