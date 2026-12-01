# llm-research-svc

**Advisory LLM event-risk research layer. Reduce-only. Shadow-only.**

The quant and microstructure services cannot "see" a hack, a depeg, a
delisting, a regulatory action or an exchange halt. This service classifies
such events with an LLM and emits **reduce-only** risk signals: AI agents are
advisory, never executive.

Signals are published on `research.signal.detected.shadow.{symbol}` with
envelope `environment="shadow"`, persisted, and scored against realized
outcomes (Brier). **Nothing consumes the shadow subject**, so it never touches
the order path.

## Pipeline

```
narrative.observations (read-only)     news RSS (+ CryptoPanic if key)
   unlocks / listings / ETF / depeg              │
            └──────────────┬───────────────────────┘
                           ▼
             EventCandidate  (ingest/*)
                           ▼
   classify → self-critique  (classifier.py; deterministic tightening:
             confidence can only go DOWN, direction can only neutralize)
                           ▼
   deterministic gateway  (gateway.py: reduce-only invariant → NO_ACTION drop →
             confidence → staleness → evidence → dedup → rate-limit)
                           ▼
   shadow publisher  (publisher.py: environment="shadow", per-symbol subject)
                           ▼
   research.signals + research.llm_calls  (store/)
                           ▼
   outcome worker  (outcome_worker.py: adverse-move? → Brier → research.outcomes)
```

## Safety guarantees (enforced, not by convention)

- **Reduce-only by type**: `ResearchDirection` has no bullish member;
  `ResearchRiskFlag` is a reduce-only vocabulary. The gateway re-checks both.
- **Shadow-only publish**: `ShadowPublisher(shadow_only=True)` raises on any
  non-shadow publish attempt. Isolation is subject-level.
- **Self-critique can only tighten**: the confidence merge is
  `min(classify, critique)` in code, so a misbehaving critique cannot make a
  signal more aggressive.
- **Validated model output**: every answer is checked against its JSON schema
  and retried once with the error fed back; a refusal is never retried.
- **Fail-soft everywhere**: a bad adapter or LLM response drops one item; the
  cycle and the service keep running.

## LLM backends

All model calls go through `LLMClient.structured_call`, implemented by
`LangChainClient` (`llm/langchain_client.py`) over a LangChain chat model.
`LLM_RESEARCH_LLM_BACKEND` picks the provider:

- `auto` (**default**) — `anthropic` when `ANTHROPIC_API_KEY` (or
  `LLM_RESEARCH_ANTHROPIC_API_KEY`) is set, otherwise `ollama`.
- `anthropic` — `ChatAnthropic`, `claude-opus-5-5` by default; structured
  output through native JSON schema, system prompt marked for prompt caching,
  server-side refusal fallback on the models that support it.
- `ollama` — `ChatOllama` against `LLM_RESEARCH_OLLAMA_BASE_URL` (default
  `http://localhost:11434`) with `LLM_RESEARCH_OLLAMA_MODEL`. Free, no key;
  needs `ollama pull <model>`.
- `cloudflare` — Workers AI through its OpenAI-compatible endpoint
  (`ChatOpenAI`); needs `LLM_RESEARCH_CLOUDFLARE_ACCOUNT_ID` and
  `LLM_RESEARCH_CLOUDFLARE_API_TOKEN`, models in `LLM_RESEARCH_CLOUDFLARE_MODELS`.

A backend whose credentials are missing leaves the service running with
classification disabled (logged), rather than failing to start.

[`evals/`](evals/README.md) holds a before/after measurement of this layer
against the earlier hand-written clients on a labelled event set.

## Other config (`LLM_RESEARCH_` prefix)

See `config.py`: `enabled`, `shadow_only` (hard guard), `confidence_min`,
`staleness_ttl_s`, `rate_limit_*`, `news_rss_urls`, `cryptopanic_api_key`,
`symbols`, `outcome_horizon_hours`, `adverse_move_threshold_pct`. Infra
settings come from the platform-common `DATABASE_URL` / `NATS_URL` when set.

## Run

```bash
# unit tests (no network/DB)
uv run pytest apps/llm-research-svc/tests/unit -q

# lint + clock ban
uv run ruff check apps/llm-research-svc && make check-clock

# database schema (research + news schemas are in the baseline migration)
make migrate

# serve (shadow-only). Requires NATS + Postgres + a model backend.
TRADING_ENV=shadow PYTHONPATH=apps/llm-research-svc/src \
  uv run uvicorn llm_research_svc.main:app --port 8020

# observe shadow output
nats sub 'research.signal.detected.shadow.>'
```

`GET /status` reports liveness and shadow-only mode. `/metrics` exposes the
`llm_research_*` series: ticks, signals by outcome, confidence, Brier score,
source errors, and per backend and model the LLM requests by outcome
(`ok`, `invalid`, `refused`, `error`), latency, tokens (uncached input, cache
reads, cache writes, output) and estimated cost. Alert on a zero
`llm_research_ticks_total` rate (stall) and a rising
`llm_research_brier_score` (miscalibration).

## News

The service also hosts the crypto news feature (`news/` package): article
ingestion into the `news` schema, a per-pair "Relevant News" panel on the
dashboard Markets page, and **operator-requested** structured AI analysis
(strict JSON schema, server-validated, forced research-only disclaimer, no
trade-instruction fields). robots.txt is enforced at runtime for the index and
every publisher page. No NATS surface: DB + HTTP only, proxied by api-gateway
under `/api/v1/news/*`. Config: `LLM_RESEARCH_NEWS_*` in `config.py`.
