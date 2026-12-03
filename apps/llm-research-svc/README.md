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
Every answer is validated against its JSON schema the same way, whichever
backend produced it.

Local Ollama works out of the box and is the default. Any of the other sources
can be added next to it; each one appears in the dashboard's backend picker
once it is configured, and `LLM_RESEARCH_LLM_BACKEND` makes it the default.

| Backend | Add it with | Notes |
|---|---|---|
| `ollama` (default) | nothing; `ollama pull <model>` | `LLM_RESEARCH_OLLAMA_BASE_URL`, `LLM_RESEARCH_OLLAMA_MODEL`, `LLM_RESEARCH_ALLOWED_MODELS`. Free; decoding is constrained to the schema. |
| `anthropic` | `ANTHROPIC_API_KEY` | `claude-opus-5-5` by default (`LLM_RESEARCH_ANTHROPIC_MODELS`). Native JSON schema, prompt caching on the system prompt, server-side refusal fallback where supported. |
| `openai` | `OPENAI_API_KEY` and `LLM_RESEARCH_OPENAI_MODELS` | `LLM_RESEARCH_OPENAI_BASE_URL` points it at any OpenAI-compatible server (OpenRouter, Groq, vLLM, LM Studio...); a local server needs no key. Set `LLM_RESEARCH_OPENAI_STRUCTURED_OUTPUT=prompt` if the endpoint rejects a JSON-schema response format. |
| `cli` | `LLM_RESEARCH_CLAUDE_CLI_ENABLED=true` | Runs `claude -p` on your own Claude Code login, no API key. Isolated: no tools, hooks, MCP servers or project files. Models are the CLI aliases (`sonnet`, `opus`, `haiku`). |
| `codex` | `LLM_RESEARCH_CODEX_CLI_ENABLED=true` | Runs `codex exec` on your own Codex login (`codex login`), no API key. Isolated: your Codex config, rules, apps, plugins, MCP connectors, shell and web search are off, read-only sandbox, nothing saved. The schema goes to `--output-schema`. `default` lets the CLI pick the model; `LLM_RESEARCH_CODEX_CLI_MODELS` adds others. |

```bash
# example: keep Ollama as the default, add OpenRouter and the Claude CLI
OPENAI_API_KEY=sk-or-...
LLM_RESEARCH_OPENAI_BASE_URL=https://openrouter.ai/api/v1
LLM_RESEARCH_OPENAI_MODELS=meta-llama/llama-3.3-70b-instruct,openai/gpt-oss-120b
LLM_RESEARCH_CLAUDE_CLI_ENABLED=true
```

Keys belong in your local `.env`, which git ignores. A backend that is
selected but not configured leaves the service running with classification
disabled (logged), rather than failing to start.

The CLI backends spend your subscription. Each research cycle classifies up
to `LLM_RESEARCH_MAX_CANDIDATES_PER_CYCLE` events every
`LLM_RESEARCH_CYCLE_INTERVAL_S`, so with a CLI as the default consider starting
with `LLM_RESEARCH_ENABLED=false` and running analyses on demand from the
dashboard.

**Adding another provider** takes a factory in `llm/providers.py` that returns
a LangChain chat model, a `BackendProfile` saying how it does structured output
(`json_schema`, or `prompt` to put the schema in the prompt), its settings in
`config.py`, and its name in `BACKENDS`. The registry, the dashboard picker,
validation, retries and metrics then work without further changes.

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
