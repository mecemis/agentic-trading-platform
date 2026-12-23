# narrative-svc

**Narrative intelligence + thematic spot monitoring.** Advisory and **read-only** —
tracks crypto narratives, sector rotation, token quality and risk, and produces
dashboard-ready intelligence. It does **not** execute trades.

Purpose: a bull-market preparation / intelligence system that shows *where
attention, liquidity, development activity and narrative strength are moving* —
so positioning is in the right themes. It is a risk-filter + exit-clock + sector
monitor, **not** an alpha-prediction oracle: a discovery tilt built on these
signals did not survive a survivorship-bias-free test.

## Pipeline

```
adapters (free-first) ─▶ point-in-time store ─▶ narrative engine ─▶ dashboard radar
   CoinGecko               append-only,            metrics +           ranked JSON
   DeFiLlama               bitemporal              lifecycle           (+ by-stage)
```

Everything routes (later) to the existing platform: any *suggested* portfolio
goes through human approval → the synchronous risk gate → execution. None of that
is wired yet — this is monitoring only.

## Modules

| Module | Responsibility |
|---|---|
| `models.py` | `Observation` — the canonical bitemporal fact (observed_at / ingested_at) |
| `store/` | point-in-time feature store: `FeatureStore` protocol + `InMemoryFeatureStore` |
| `adapters/` | `SourceAdapter` protocol + `CoinGeckoAdapter`, `DeFiLlamaAdapter` (inject httpx) |
| `narrative/metrics.py` | pure: momentum, acceleration, drawdown, percentile, **lifecycle classifier** |
| `narrative/tracker.py` | store → per-narrative snapshots (strength, momentum, accel, lifecycle, TVL) |
| `narrative/rollup.py` | protocol TVL → per-narrative TVL (joined by gecko_id via membership) |
| `output/dashboard.py` | snapshots → dashboard-ready narrative-radar JSON |
| `scoring/` | gate-then-score model + `TokenScorer` + investable filter + **membership resolver** (score tokens within a narrative) |
| `output/opportunities.py` | scored tokens → tiered (low/med/high) opportunity JSON |
| `portfolio/` | suggested thematic portfolios: 3 templates + core-plus-satellite builder (advisory) |
| `api.py` | FastAPI read API (narratives / opportunities / detail / member tokens / portfolios) |
| `runner.py` | one monitoring cycle (fail-soft per adapter) |
| `main.py` | CLI live smoke / persistent ingest |

## Lifecycle states

`emerging → accelerating → mania → exhaustion → rotation` (+ `dormant`),
classified deterministically from strength / momentum / acceleration / drawdown
(versioned thresholds in `LifecycleThresholds`). Provisional on day one (uses 24h
change); **sharpens as point-in-time history compounds across daily runs**.

## Run

```bash
# unit tests (30, ~0.1s, no network/DB)
uv run pytest apps/narrative-svc/tests/unit -q

# live smoke against the free APIs -> prints top narratives + writes narrative_radar.json
PYTHONPATH=apps/narrative-svc/src uv run python -m narrative_svc.main

# integration tests (need Postgres: make docker-up && migrate first)
uv run pytest apps/narrative-svc/tests/integration -q

# serve the read API (reads point-in-time data from Postgres)
DATABASE_URL=postgresql+asyncpg://platform:platform@localhost:5432/platform \
  PYTHONPATH=apps/narrative-svc/src \
  uv run uvicorn --factory narrative_svc.api:build_app_from_env --port 8080
# -> GET /narratives  /narratives/{id}  /narratives/{id}/tokens  /opportunities  /tokens/{id}  /portfolios
#        /capital-flows  /ingest/status  /health
```

### Persistent ingest (history compounds across runs)

```bash
# one-time: create the narrative schema (migration 0024)
cd infrastructure/alembic && uv run alembic upgrade head && cd -

# run a persistent cycle -> writes point-in-time rows to narrative.observations
NARRATIVE_PERSIST=1 DATABASE_URL=postgresql+asyncpg://platform:platform@localhost:5432/platform \
  PYTHONPATH=apps/narrative-svc/src uv run python -m narrative_svc.main
```

The read API runs this cycle itself (`narrative_svc.scheduler`): at start when
the last collection is older than `NARRATIVE_INGEST_INTERVAL_HOURS` (default 24)
or there is none, then once per interval; a failed cycle is retried within the
hour. `NARRATIVE_INGEST_ENABLED=false` turns it off. `GET /ingest/status` says
whether it runs and when it last collected; the dashboard's narrative pages
show that line, and explain an empty page with it. Daily runs let momentum,
acceleration and lifecycle sharpen from real history rather than the day-one
24h-change fallback. The command above still runs one cycle by hand.

## Status

- **Slice 1 (shipped)** — point-in-time store, CoinGecko + DeFiLlama free adapters,
  narrative/category tracking, lifecycle, dashboard-ready output.
- **Slice 1.5 (shipped)** — Postgres-backed `PostgresFeatureStore` + Alembic
  migration `0024` (`narrative.observations`, append-only bitemporal, idempotent
  natural key); env-driven persistent ingest entrypoint. Bulk inserts chunked
  under asyncpg's param limit. Demonstrated live: 399 narratives (multi-snapshot)
  + 6,727 protocols persisted. 35 tests (30 unit + 5 integration), 82% cov,
  mypy/ruff/clock clean.
- **Slice 2 (shipped)** — token scoring + risk tiers. CoinGecko **markets** adapter
  (token-level price/mcap/FDV/volume/supply); pure **gate-then-score** model
  (`scoring/model.py`) → composite score [0,1] + **low/med/high risk tier**
  (liquidity / size / dilution gates); `TokenScorer` over the store with an
  **investable-universe filter** (excludes stablecoins + wrapped/staked proxies);
  `build_opportunities` tiered output. Wired into the cycle (`opportunities.json`).
  Live: 250 tokens scored. 66 tests, 86% cov, mypy/ruff/clock clean.
- **Slice 3 (shipped)** — **FastAPI read API** (`api.py`): `/narratives`,
  `/opportunities`, `/narratives/{id}`, `/tokens/{id}`, `/health`. Built from any
  `FeatureStore` (Postgres in prod, in-memory in tests via ASGITransport).
  Run with `uvicorn --factory narrative_svc.api:build_app_from_env`. 71 tests, 87% cov.
- **Slice 2b (shipped)** — **token↔narrative membership**. CoinGecko category-members
  adapter (per-category resilient + 429 retry/backoff) emits a `narrative_members`
  observation (token ids) per narrative; `scoring/membership.py` resolves + scores a
  narrative's members; `GET /narratives/{id}/tokens` serves them tiered. The cycle
  drills the top-K narratives. Live: 49 scored AI-narrative tokens served. 76 tests,
  87% cov. NOTE: the multi-category drill is CoinGecko free-tier rate-limited — a
  CoinGecko API key is recommended for production.
- **Slice 2c part 1 (shipped)** — **protocol-TVL → narrative rollup**
  (`narrative/rollup.py`). DeFiLlama adapter now captures `gecko_id`; the rollup sums
  a narrative's member-token protocol TVL (joined by gecko_id) into a per-narrative
  `tvl` observation, surfaced on the radar. Rate-limit-free (composes existing data).
  Live: `decentralized-finance-defi` → $21.2B (Lido, JustLend, Pendle…). 80 tests, 87% cov.
- **Paper portfolios (shipped)** — `portfolio/`: 3 templates (Conservative/Balanced/
  Aggressive) + a pure core-plus-satellite builder (fixed BTC/ETH core; risk-tier-
  filtered, score-weighted, per-token-capped satellites; never over-concentrates).
  `GET /portfolios` serves all three. **Advisory only — no execution.** Live: 214
  tokens → 3 fully-invested portfolios. 87 tests, 88% cov.

## Roadmap

- **Approvals** — record a human accept/reject decision per suggested portfolio
  (the last piece of the human-approval workflow).

- **Slice 2c part 2** — GitHub dev-activity + token-unlock adapters (feed dev/unlock
  factors into the score). Both need an API key / new data source — defer until a
  key is provisioned (would otherwise worsen the free-tier rate limits).
- **Dashboard** — React views consuming the read API (radar, opportunities, detail).
- **Slice 3** — paper portfolios + human-approval records; Reddit/Farcaster/Trends
  adapters; React dashboard views.
- **Slice 4** — scheduler + Grafana panels; paid V2 adapters (Nansen/X/LunarCrush)
  behind per-source H0 gates.
