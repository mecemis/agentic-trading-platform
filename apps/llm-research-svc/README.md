# llm-research-svc

**Advisory LLM event-risk research layer. Reduce-only. Shadow-only (v1).**

Fills the platform's structural blind spot: the quant/microstructure stack can't
"see" a hack, depeg, delisting, regulatory action, or exchange halt. This service
classifies such events with an LLM and emits **reduce-only** risk signals —
matching Critical Invariant #1 (*AI agents are advisory, never executive*).

In v1 it is **shadow-only**: signals are published on
`research.signal.detected.shadow.{symbol}` with envelope `environment="shadow"`,
persisted, and scored against realized outcomes (Brier). **Nothing consumes the
shadow subject** — it never touches the capital path. Promotion is a separate,
gated step (see the plan's *Merge point*).

## Pipeline

```
narrative.observations (read-only)     free-first news RSS (+ CryptoPanic if key)
   unlocks / listings / ETF / depeg              │
            └──────────────┬───────────────────────┘
                           ▼
             EventCandidate  (ingest/*)
                           ▼
   classify → self-critique  (classifier.py; Claude; deterministic tightening:
             confidence can only go DOWN, direction can only neutralize)
                           ▼
   deterministic gateway  (gateway.py: reduce-only invariant → NO_ACTION drop →
             confidence → staleness → evidence → dedup → rate-limit)
                           ▼
   shadow publisher  (publisher.py: environment="shadow", per-symbol subject)
                           ▼
   research.signals + research.llm_calls  (store/, migration 0029)
                           ▼
   outcome worker  (outcome_worker.py: adverse-move? → Brier → research.outcomes)
```

## Safety guarantees (enforced, not by convention)

- **Reduce-only by type**: `ResearchDirection` has no bullish member;
  `ResearchRiskFlag` is a reduce-only vocabulary. The gateway re-checks both.
- **Shadow-only publish**: `ShadowPublisher(shadow_only=True)` raises on any
  non-shadow publish attempt. Isolation is subject-level (Invariant #4).
- **Self-critique can only tighten**: confidence merge is `min(classify, critique)`
  in code — a mis-behaving critique cannot make a signal more aggressive.
- **Fail-soft everywhere**: a bad adapter/LLM response drops one item; the cycle
  and service keep running.

## Config (`LLM_RESEARCH_` prefix)

Key settings (see `config.py`): `enabled`, `shadow_only` (hard v1 guard),
`llm_backend` (**default `ollama`**), `ollama_model`, `ollama_base_url`,
`confidence_min` (0.7), `staleness_ttl_s`, `rate_limit_*`, `news_rss_urls`,
`cryptopanic_api_key`, `symbols`, `outcome_horizon_hours`,
`adverse_move_threshold_pct`.

**LLM backend** (`llm_backend`):

- `ollama` (**default**) — local model via Ollama, **free, no API key**. Set
  `LLM_RESEARCH_OLLAMA_MODEL` (default `qwen2.5:14b`) and
  `LLM_RESEARCH_OLLAMA_BASE_URL` (default `http://localhost:11434`). One model
  serves both the classify + self-critique passes. Requires `ollama pull <model>`.
- `cli` — Claude Code CLI (`claude -p`) using operator auth, no key.
- `anthropic` — Anthropic SDK (+ `ANTHROPIC_API_KEY`); with no key it boots and
  idles (classification disabled, logged).

Shadow mode is the point: run a cheap/local model and let the Brier score tell
you whether its reduce-only flags are calibrated before anything is promoted.

## Run

```bash
# unit tests (no network/DB)
uv run pytest apps/llm-research-svc/tests/unit -q

# lint + types + clock ban
uv run ruff check apps/llm-research-svc && uv run mypy apps/llm-research-svc/src && make check-clock

# apply the DB migration (creates the research schema; run against your target DB)
cd infrastructure/alembic && uv run alembic upgrade head && cd -

# serve (shadow-only). Requires NATS + Postgres + a local Ollama model.
ollama pull qwen2.5:14b
TRADING_ENV=shadow \
  PYTHONPATH=apps/llm-research-svc/src \
  uv run uvicorn llm_research_svc.main:app --port 8020

# observe shadow output
nats sub 'research.signal.detected.shadow.>'
```

`GET /status` reports liveness + shadow-only; `/metrics` exposes the
`llm_research_*` counters/gauges (ticks, signals by outcome, confidence, Brier,
LLM cost, source errors). Alert on `llm_research_ticks_total` rate == 0 (stall)
and rising `llm_research_brier_score` (miscalibration).

## Deploy (shadow-only)

Run as a background service with `TRADING_ENV=shadow` (launchd/pm2). Do **not**
add it to any live compose profile. It preempts to the mainnet execution soak:
this is the background track (see plan Context).

Provision the NATS stream once (`uv run python scripts/setup_nats.py` — now
includes `RESEARCH`) and apply migration `0029` on the target DB. Infra env:
the service prefers the platform-common `DATABASE_URL` / `NATS_URL` when set
(falling back to `LLM_RESEARCH_DATABASE_URL` / `LLM_RESEARCH_NATS_URL`), and
needs a reachable Ollama at `LLM_RESEARCH_OLLAMA_BASE_URL` with the model pulled.

## News feature (2026-07-06)

The service also hosts the **crypto news feature** (`news/` package): Finviz-indexed
article ingestion → `news` schema (migration `0034`) → per-pair "Relevant News" panel
on the dashboard Markets page → **operator-requested** structured AI analysis (strict
JSON schema, server-validated, forced research-only disclaimer, no trade-instruction
fields). Robots.txt is enforced at runtime for the index and every publisher page.
No NATS surface — DB + HTTP only, proxied by api-gateway under `/api/v1/news/*`.
Design: `docs/plans/2026-07-06-crypto-news-feature.md` · Runbook:
`docs/runbooks/news-ingestion.md` · Config: `LLM_RESEARCH_NEWS_*` in `config.py`.

## Status

- **Shipped (v1 shadow):** contract (`research.signal.v1`), classifier
  (classify + self-critique), gateway, shadow publisher, ingestion (narrative
  reader + RSS + CryptoPanic), Postgres store + migration 0029, Brier outcome
  worker, background loops. All unit-tested; ruff/mypy/clock clean.
- **Needs integration verification (infra):** run migration 0029 on the target
  DB; integration test store + narrative reader against Postgres; confirm the
  candle fetcher against live `market_data.candles` (schema/columns reconciled —
  `market_data.candles`, `close_time`, `exchange='binance'`; integration just
  confirms symbol-format match + data presence); real end-to-end smoke with
  NATS + Claude.
- **Deferred (gated):** promotion off shadow into the risk-engine advisory path;
  full bull/bear debate; paid news sources; additional structured event types
  (listings/ETF/depeg metric mappings) in `ingest/narrative_reader.py`.
