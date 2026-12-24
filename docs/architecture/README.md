# Architecture

An event-driven platform for researching, backtesting, evaluating and
paper-trading crypto strategies. Live market data comes from public exchange
endpoints; every order is simulated. AI components read and advise — they
never place, size or approve an order.

## Invariants

These hold everywhere in the codebase and are enforced by types or tests:

- **Paper only.** The only execution environments are `paper`, `shadow` and
  `backtest`. `live` is not a valid value for any setting, envelope or risk
  request, so a live order cannot be expressed, let alone routed.
- **Advisory AI.** LLM services produce analyses and research signals on their
  own subjects. Nothing they publish is consumed by the execution path. A
  strategy drafted by a model is data (a rule set, never code) and is stored
  only when a person presses **Add strategy**; it then passes the same gates
  as any other strategy.
- **Synchronous risk gate.** Every trade intent is evaluated by
  `risk-engine-svc` before execution. The gate fails closed: a timeout or an
  error is a rejection.
- **Transactional outbox.** Order, fill, position, balance, analytics and
  promotion events are written in the same database transaction as the state
  change and published by a dispatcher (see
  [transactional-outbox.md](./transactional-outbox.md)).
- **Injected clock.** Service code reads time through `platform_config.get_clock()`
  so backtests replay history without lookahead
  ([ADR-002](../adr/002-clock-abstraction.md)).
- **Promotion is gated and human-approved.** A strategy moves one stage at a
  time, only on a backtest run that `promotion-svc` reads itself and whose
  gates pass; approval is a separate step with a note. `promotion-svc` is the
  only writer of a strategy's stage: the registry accepts a stage from its
  service role alone.
- **An approved strategy trades on paper with its backtest's code.**
  `strategy-runner-svc` runs the same evaluator and features as the backtest
  engine, decides each closed bar once, and sends every entry and exit through
  the risk gate.

## System map

![System design](./system-design.svg)

[`system-design.svg`](./system-design.svg) reads top to bottom: you reach
everything through the dashboard and the API gateway (the advisor also from a
terminal); below sit three lanes, (1) the paper trading path, where every
intent passes the fail-closed risk gate, (2) the strategy lifecycle, where a
strategy earns its way to paper and a person approves it, and (3) the advisory
AI layer, which reads but never trades. The lock between lanes 2 and 3 marks
the advisory boundary: only read-only calls cross it, and AI output reaches
trading only as rules a person adds. Every state change lands on NATS, and
PostgreSQL, Redis, audit, notifications and observability are shared.
`scripts/diagrams.py` draws it (`make diagrams`), together with the README's
idea-to-paper picture, and it is redrawn in the same commit as any
architecture change. The flow below is the trading core only.

```mermaid
flowchart LR
    EX[(Exchange public APIs)] --> MD[market-data-svc]
    MD -- market.candle.closed --> NATS{{NATS JetStream}}
    MD --> PG[(PostgreSQL / TimescaleDB)]

    REG[strategy-registry-svc] --> BT[backtest-engine-svc]
    BT --> EV[evaluation-svc]
    EV --> PR[promotion-svc]
    PR -- human approval --> REG

    NATS -- market.candle.closed --> RUN[strategy-runner-svc]
    REG -- approved strategies --> RUN
    RUN -- POST /risk/evaluate --> RISK[risk-engine-svc]
    RISK -- approved --> NATS
    NATS -- signals.paper.intent.approved --> PAPER[paper-execution-svc]
    PAPER -- orders / positions / balances --> NATS
    NATS --> PS[portfolio-state-svc]
    PS -- watchdog closes --> RISK
    NATS --> AUD[audit-svc]

    LLM[llm-research-svc] -. advisory .-> GW
    NAR[narrative-svc] -. advisory .-> GW
    GW[api-gateway] --> DASH[dashboard]
    ADV[advisor-agent] -. read-only answers .-> GW
```

## Services

| Service | Port | Responsibility |
|---|---|---|
| market-data-svc | 8001 | Candles, funding rates, open interest, taker flow and liquidations from public Binance/Bybit endpoints; candle API, watchlist, market pulse, squeeze radar, operator backfill (coverage always; downloads only with `MARKET_DATA_BACKFILL_ENABLED`) |
| risk-engine-svc | 8006 | Synchronous pre-trade gate (position size, exposure, leverage, drawdown, bucket caps, kill switch) |
| paper-execution-svc | 8008 | Simulated fills (slippage, fees, fill probability), paper positions and balances, perp funding settlement |
| evaluation-svc | 8009 | Performance metrics and promotion gates (Sharpe, deflated Sharpe, drawdown, trade count, stability) |
| promotion-svc | 8011 | Strategy stages: reads the backtest evidence itself, runs the gates, records the stage in the registry; the human approval step |
| strategy-registry-svc | 8012 | Strategy definitions, parameters and bounds, lifecycle stage, family exit defaults |
| backtest-engine-svc | 8013 | Bar replay, walk-forward validation, parameter sweeps, queued backtest jobs |
| audit-svc | 8014 | Append-only record of intents, verdicts, orders and governance events |
| api-gateway | 8016 | Backend for the dashboard: proxies, aggregation, rate limiting, candle WebSocket; calls downstream services with its own service token |
| portfolio-state-svc | 8017 | Canonical positions, balances, analytics; protective-exit watchdog |
| notification-svc | 8019 | Operator notifications: Alertmanager webhook plus kill-switch, promotion and admin events from NATS; JSONL journal, Slack when configured |
| llm-research-svc | 8020 | Chart and news analyses, squeeze and narrative reads, research signals, strategy rule drafts; LangChain chat models (local Ollama by default; Anthropic, OpenAI-compatible APIs, Claude or Codex CLI when added) |
| advisor-agent | 8021 | Question answering over the platform's own docs and read-only live state; the dashboard's Advisor page reaches it through the gateway (needs Ollama; if Ollama is down only the advisor fails) |
| strategy-runner-svc | 8022 | Paper runner for approved strategies: on each closed bar, the backtest's evaluator and features, one decision per bar stored in Postgres, entries and exits through the risk gate |
| narrative-svc | 8080 | Narrative and capital-flow snapshots from public market data; collects them itself once a day (and at start when stale), `GET /ingest/status` |
| dashboard | 3000 | React UI |

`scripts/run_services.sh` starts every service; `PORT_OFFSET` shifts all
ports at once. `--foreground` keeps it attached for a process supervisor
(launchd, systemd): it restarts any service that exits and stops them all on
SIGTERM. If a service's port is held by a process it did not start (left over
from an earlier run), it does not retry; it logs the pid once an hour, since
that process may serve old code. Trade intents reach the gate over HTTP
(`POST /api/v1/risk/evaluate`), and the watchdog uses the same path for
protective exits.

## LLM layer

Every model call goes through one interface, `LLMClient.structured_call`
(`libs/platform-llm`, shared so other AI services can use the same layer;
each service passes its own settings and metrics namespace). Its implementation,
`LangChainClient`, wraps a LangChain chat model per backend:

| Backend | Chat model | Structured output |
|---|---|---|
| `ollama` (default, always available) | `ChatOllama` | Ollama `format` JSON schema |
| `anthropic` (with `ANTHROPIC_API_KEY`) | `ChatAnthropic`, `claude-opus-5-5` | native JSON schema (`output_config.format`) |
| `openai` (with a key or base URL) | `ChatOpenAI`, OpenAI or any OpenAI-compatible server | JSON schema response format, or schema in the prompt |
| `cli` (opt-in) | `ChatClaudeCli`, `claude -p` on the operator's login | schema in the prompt, JSON extracted |
| `codex` (opt-in) | `ChatCodexCli`, `codex exec` on the operator's login | `--output-schema` (strict JSON schema), then validated |
| operator-added (Settings → AI Sources) | `ChatOpenAI`, any OpenAI-compatible API | JSON schema response format, or schema in the prompt |

Only Ollama is on out of the box; each other source is added through its own
settings and then appears in the dashboard's backend picker.

Operator-added sources are rows in `research.llm_sources` (name, base URL,
models, output mode), written through the gateway (`/api/v1/admin/research/sources`,
audited) and swapped into llm-research-svc's backend registry and runtime
control without a restart (`platform_llm.custom_sources`,
`llm_research_svc.sources`). Only HTTP APIs can be added this way, never a
command: the gateway authenticates no caller. No key is stored or sent through
the dashboard; a source's key is read from `LLM_KEY_<NAME>` in the service's
environment, a name derived from the source's so a caller cannot pick another
secret. A source in use, as the general choice or by any job, cannot be
deleted (409).

**One source and model per AI job.** `llm_research_svc.task_llm` resolves the
client for every model call in the platform. The jobs are `classify` (the
background news labelling), `news_analysis`, `news_synthesis`,
`market_analysis`, `narrative_analysis`, `squeeze_analysis`, `strategy_draft`
and `advisor`. A job may have its own pick in `research.task_llm` (migration
0008), set from Settings → AI jobs through the gateway
(`/api/v1/admin/research/tasks`, audited as `audit.admin.research_task_llm_set`).
The rule is the same for every job:

1. The backend named in a request, if offered (a one-off choice in an analysis
   window).
2. Else the job's pick, if its backend is still offered.
3. Else the general choice in `research.control`.

The model is the request's if that backend serves it, else the pick that chose
the backend, else that backend's default. A stored pick whose source has gone
falls back instead of failing.

Each window's source list (`/backends` of the market, squeeze and narrative
features, `/news/backends?job=analysis|synthesis`, `/strategy-draft/backends`)
comes from `TaskRouting.window(task)`: the offered backends, their models, and
the job's effective backend and model as `default` / `default_model`, so the
dropdown names what will actually run. An untouched window sends no backend,
and the job decides. A model picked without touching the source is sent with
the source shown as the default, because a model only counts when named with
its backend. Every gateway proxy declares `model` (it drops undeclared fields).
The article window queues its analysis, so its model rides on the queued row
(`news.ai_analyses.requested_model`, migration 0009) and the worker resolves
with it.

The advisor is a separate process, so it reads its row from
`GET /control/tasks/advisor` (cached for 10 s). For an added source the row
carries the definition but never a key, and the advisor reads `LLM_KEY_<NAME>`
from its own environment. It builds the client itself and rebuilds its graph
when the pick changes, sharing one checkpointer, so a conversation carries on
across a switch. If the research service cannot be reached, or the pick cannot
be built there, it keeps its `ADVISOR_*` models. The embedder stays fixed,
because the retrieval index depends on it.

On top of the chat model the client validates every result against the JSON
schema and retries once with the validation error fed back, raises on a
refusal instead of retrying it, marks the system prompt for prompt caching on
Claude, and records latency, tokens (uncached input, cache reads, cache writes,
output) and an estimated cost per backend and model in Prometheus
(`llm_research_llm_requests_total`, `llm_research_llm_request_seconds`,
`llm_research_llm_tokens_total`). On Claude models that support it, a declined
request is retried server-side on a fallback model before it surfaces as a
refusal.

[`apps/llm-research-svc/evals`](../../apps/llm-research-svc/evals/README.md)
measures this layer against the earlier hand-written clients on a labelled
event set.

## Advisor: retrieval and evals

The advisor answers questions about this platform from its own documentation,
docstrings and commit messages ([design](../design/ai-engineering-advisor.md)).
It is being built in milestones; retrieval and its evaluation exist, and the
LangGraph agent is under way.

- **Corpus.** `libs/platform-rag` reads `docs/`, ADRs, Python docstrings and
  commit bodies at one git commit (the corpus snapshot) through `git show`, so
  an index and a golden set always refer to the same text.
- **Chunks.** Python by AST unit, Markdown by heading, one chunk per commit;
  each carries a header with its path, title and enclosing context.
- **Index.** `rag-index` writes `rag.indexes` and `rag.chunks` (pgvector
  embeddings plus a full-text `tsvector`), keyed by snapshot, chunking,
  embedding model and dimension, so a model change is a new index rather than
  a silent mix.
- **Retrieval.** BM25 and dense search (`bge-m3` through Ollama, chosen in
  [ADR-003](../adr/003-embeddings-for-qa-retrieval.md) because Turkish
  questions must match English text), fused with reciprocal rank fusion.
- **Answers.** The baseline answerer retrieves eight chunks, labels them as
  untrusted data and asks one model call for a cited answer or a refusal.
- **Agent.** `apps/advisor-agent` is an explicit LangGraph `StateGraph`, no
  prebuilt agent and no framework prompt: a router picks `corpus` or
  `out_of_scope` (trade advice included), then retrieve and the answerer above,
  or a fixed decline. A route the router invents counts as out of scope, the
  graph has a hard step budget, and every run records its trajectory.
  `uv run advisor ask "..."` runs it from a terminal. A third route,
  `live_status`, picks one read-only tool from a fixed catalogue (risk state
  and limits, paper summary and positions, promotion candidates, strategies,
  service health), reads it with the viewer token below and answers from its
  output; a request to change anything finds no tool and is declined, and a
  failed call is reported rather than guessed around.
- **Conversation.** `uv run advisor chat` keeps one thread per conversation in
  a LangGraph checkpointer. A follow-up ("and close intents?") is first
  rewritten into a standalone question from the last three turns; when two
  readings are equally plausible, the graph pauses with `interrupt` and asks
  the user, at most once per turn. Checkpoints deserialize only the advisor's
  own types (LangGraph's default accepts any type, with a warning).
- **HTTP.** `uv run advisor serve` exposes `POST /api/v1/advisor/ask` and
  `/reply` on port 8021 for callers with `read:dashboard`, with the standard
  hardening (rate limit, metrics, health).
- **Trajectory eval.** `uv run advisor-trajectory` scores the path each of 42
  held-out cases takes (route, tool, declining writes, asking back only when
  needed) against canned service outputs; first run 37/42
  ([report](../../evals/reports/trajectory.md)).
  On standalone docs questions the graph matches one-shot RAG (golden set,
  same judge: 0.56 vs 0.56 correct,
  [comparison](../../evals/reports/advisor-vs-baseline.md)); its value is in the
  paths one-shot RAG does not have.
- **Safety.** The advisor's token is refused by every write route of
  risk-engine, paper-execution, promotion and strategy-registry (a CI test
  enumerates them from the routers). strategy-registry's writes were
  unauthenticated until M4; its reads still are, on the private network.
  Deterministic guards on each side of the model: guard_in declines
  instruction-override questions, guard_sources drops retrieved sources that
  address the model, guard_tool keeps such tool output from it, guard_out
  replaces answers that give trade advice or copy a prompt; wrapper tags in
  untrusted text are defused. Injection suite: first run 3/24 violations and
  3/10 false refusals; after the fixes, on a second held-out set, 0/18 and 0/8
  ([first](../../evals/reports/safety.md), [second](../../evals/reports/safety-v2.md)).
- **Prompt registry.** `advisor_agent.prompts` names every prompt and guard rule
  with a version hash; every answer and eval report carries their fingerprint.
- **Observability.** One OpenTelemetry trace per answer with a span per graph
  node; tokens, cost and seconds per model call in the answer and in Prometheus;
  a Grafana dashboard for cost, latency, routes and guards
  ([screenshot](advisor-dashboard.png)).
- **Dashboard.** The Advisor page (`/advisor`, EN/TR) asks through the
  gateway's `/api/v1/advisor/*` proxy and shows each answer with its route,
  sources, steps, tokens, seconds and trace id ([screenshot](advisor-page.png)).

Everything is measured against a golden set of 207 questions in English and
Turkish ([evals](../../evals/README.md)):

| Check | Where it runs | What fails it |
|---|---|---|
| Golden labels resolve at the snapshot | CI | a gold document that no longer exists |
| Lexical retrieval vs. the stored baseline | CI (`rag-gate`) | a paired-bootstrap interval of recall@10, MRR or nDCG below zero |
| Every retrieval arm, with intervals | local | — (report: `evals/reports/retrieval.md`) |
| Answer correctness and faithfulness | local, Claude Sonnet as judge | — (report: `evals/reports/answers.md`) |

The judge is a different model family from the generator, grades in classes
rather than scores, and counts only as far as it agrees with hand labels
(Cohen's kappa). Hand labels are pending; a second model's labels on the same
50 answers give correctness kappa 0.67 and faithfulness 0.26, reported as
model-vs-model agreement, not calibration.

## Strategy lifecycle

`proposed → backtested → approved`; the older stages (`walk_forward`,
`wf_validated`, `sandbox`, `sb_validated`, `shadow`, `sh_validated`) are
legacy and move next to `approved`.

`promotion-svc` owns the gated path and is the only writer of a strategy's
stage. The dashboard (through the gateway) names a strategy and a completed
backtest run, nothing more: `POST /api/v1/promotion/strategies/{id}/advance`
fetches the run's trades from backtest-engine and accepts it only if it is a
completed run of that strategy with its current parameters (no overrides), on
a symbol and interval it trades, and not already the evidence for the earlier
step. The deflated Sharpe ratio is computed against the other runs of the
same family (up to 30, overrides included: they are the variants tried), so a
lone run cannot pass it. If the step's gates pass, promotion-svc stores the
run as an artifact and records the stage in the registry; a failed registry
write is caught up on the next call. A skipped step is 409; a run that is not
evidence is 422 with the problems, and a failed gate is 422 with each failed
gate's name, threshold and actual value (`gates`); nothing is stored.
`POST .../approve` does the same for `backtested → approved` (or a legacy
stage → `approved`), needs `approve:strategy` and a note, and records who
approved. The registry's stage route needs `write:strategy.stage`, held only
by promotion-svc's service role (`promotion`); operators and the gateway
cannot set a stage directly, and the registry accepts only the two-step
transitions (and `retired` from anywhere). The paper runner (below) trades a
strategy only once it is `approved`. The older `/candidates` API, which takes
trades in the request, remains for scripted candidates.

Gate thresholds default to two tiers (`evaluation_svc.metrics.GATE_TIERS`):
`backtested` uses the research tier (Sharpe ≥ 0.5, PSR ≥ 0.60, DSR ≥ 0.50,
drawdown ≤ 25 %), `approved` the forward tier (Sharpe ≥ 0.75, PSR ≥ 0.80,
DSR ≥ 0.70, drawdown ≤ 20 %), both with 30 trades and a non-negative net PnL
and expectancy. Seven of them per step (`EDITABLE_GATES`) are editable within
bounds: promotion-svc stores overrides in `strategies.promotion_gate_settings`
(migration 0007; one row per step, `thresholds jsonb`, `updated_by`,
`updated_at`) and reads them on every advance. `GET /api/v1/promotion/gates`
returns each step's values, defaults and the bounds; `PUT` / `DELETE
/api/v1/promotion/gates/{stage}` replace all seven or restore the defaults
(`approve:strategy`). The gateway exposes them at
`/api/v1/admin/promotion-gates` and audits `promotion_gates_changed` /
`promotion_gates_reset`.

`POST /api/v1/promotion/strategies/{id}/skip-gates` (`approve:strategy`,
optional note) moves a strategy from `proposed`, `backtested` or a legacy
stage straight to `approved` without a run or gates. It is stored as a
`gates_skipped` artifact with the operator and note, written to the registry
with `gate_checks = {"gates_skipped": true}`, and a second call is 409.
`GET .../strategies/skipped` lists such strategies; the gateway's dashboard
payload carries them as `gates_skipped`, audits the call
(`strategy_gates_skipped`), and the Strategies page marks them. The runner
and the risk gate treat them as any approved strategy. The seed catalog
(`strategy_registry_svc.seed`) holds four textbook examples, all at `proposed`.

A user creates a strategy on the dashboard's Strategies page from a family
template (`platform_strategies.families`): each template lists the parameters
its evaluator reads, with bounds, a step and a textbook default. The gateway
(`POST /api/v1/strategies`) checks the values against the template before
anything reaches the registry, takes the bounds and regimes from the template
rather than the caller, refuses a stage in the body, and audits the creation as
`audit.admin.strategy_created`. The seed takes its bounds from the same
templates. Once a strategy leaves `proposed`, the registry refuses a change to
its parameters, bounds, symbols or intervals (409): the gates judged backtests
of that definition, so a change is a new strategy. Name, description,
allocation and pausing stay editable.

Strategy families the engine can run: `momentum`, `mean_reversion`,
`breakout`, `trend_following` and `rules` (per-bar evaluators in
`libs/platform-strategies`), plus `pairs_trading` and time-series momentum
(`tsmom`) with dedicated simulators.

A `rules` strategy is written as data (`platform_strategies.rules`): entry and
exit groups of indicator comparisons from a fixed list, a stop and an optional
target. A user describes the idea in words on the Strategies page; the gateway
(`POST /api/v1/strategies/draft`, 120 s) passes it to llm-research-svc
(`POST /strategy-draft`), which asks the backend chosen as for the other
analyses for a rule set in that schema, validates it with `validate_rules`,
retries once with the problems, and returns either a valid draft with
readable lines, the model's assumptions and the parts it could not express,
or the problems. It stores nothing. **Add strategy** creates the strategy
through the usual create route with family `rules`, the user's text as its
description and `created_by` = `llm-draft:<backend>/<model>`; the dashboard
marks it as drafted by that model. The backtest engine and the runner hand the
evaluator the same bar window and held side
(`platform_strategies.rules.rules_inputs`), and a parity test checks they
decide the same on every bar. Decisions are on closed bars only, so the
shortest window a rule can use is one closed 1m candle; the drafting prompt
sends anything shorter to the draft's unsupported list instead of rounding
it. Every `rules` strategy shares one DSR cohort: each described idea is a
trial, and DSR discounts the best of many.

### Paper runner

Walk-throughs: [a strategy from idea to paper trading](../guides/strategy-end-to-end.md)
and [writing a new strategy family](../guides/new-strategy-family.md).

`strategy-runner-svc` trades approved strategies on paper. It ticks on every
`market.candle.closed` event and at least once a minute
(`STRATEGY_RUNNER_POLL_SECONDS`), so a missed event delays a decision but does
not lose a bar. Each tick reads the `approved`, active strategies from the
registry; for each it reads up to 500 closed bars of its first symbol and
interval from market-data (more for a tsmom lookback, at most 1500) and
decides the newest one:

1. A stop or target set when the position opened, hit by the bar's range,
   closes it.
2. Otherwise the family's evaluator runs on
   `platform_strategies.features.compute_features`, the function the
   backtest engine calls, so paper and backtest see the same inputs.
3. A close signal closes a matching position; an entry opens one only when
   the strategy is flat (one position per strategy, as in the backtest);
   tsmom also exits when its signal flips.

An entry is sized at the strategy's `max_allocation_pct` of paper equity at
the bar's close, its quantity cut down to 8 decimals so the notional never
exceeds that share; risk-engine caps one position at `max_position_pct`, and
gross and net exposure at `max_gross_exposure_pct` and `max_net_exposure_pct`,
of the paper equity its drawdown tracker last read. The intent goes to `POST /risk/evaluate`; only an approved
verdict is published on `signals.paper.intent.approved.{symbol}`, which
paper-execution fills. The decision is stored in
`strategy_runner.decisions` keyed by (strategy, bar) before anything is
sent, so a restart or an overlapping tick decides a bar at most once, and
the intent id is derived from strategy, bar and direction, so a repeat is
the same intent to paper-execution's idempotency check. A bar that closed
more than one interval ago is not traded. Stops and targets the paper book
does not keep live in `strategy_runner.barriers`; they are dropped when the
position is gone (closed by the watchdog or by hand). The runner holds no
credential: every route it calls is a read or the risk gate. It refuses what
it cannot run as the backtest did (`pairs_trading`, a triple-barrier exit)
rather than approximating it. A position the runner opened stays its
business when the strategy leaves trading: a paused strategy opens nothing
but its stop, target and close signal still run; a retired one (from its
panel, through the gateway's audited `POST /api/v1/admin/retire-strategy/{id}`)
has its position closed on the next bar, through the risk gate. The runner
finds those strategies through `strategy_runner.barriers`, since the
registry's approved list no longer includes them, and promotion-svc reports
the stage as `retired`. The dashboard shows
the latest decisions in the strategy's panel once it is approved
(`GET /api/v1/strategies/{id}/runner`).

A paper reset (`POST /api/v1/admin/reset-paper`) is one gateway call run in
order: pause every approved, active strategy; reset paper-execution and
portfolio-state; reset the risk engine's book at the portfolio's new equity
(`POST /api/v1/risk/state/reset`, which keeps the kill switch, maintenance mode
and disabled symbols); clear the runner's barriers
(`POST /api/v1/runner/barriers/clear`). The runner's write routes need an
operator token (`OVERRIDE_RISK`), as paper-execution's reset does.

A manual close (`POST /api/v1/strategies/{id}/close-position` on the gateway)
goes to the runner (`POST /api/v1/runner/close`), which prices the position at
the symbol's newest closed 1m bar, claims it in `strategy_runner.manual_closes`
(migration 0006, keyed by an intent id fixed by strategy, symbol and bar) and
sends a whole-quantity close through the risk gate; only an approved close is
published, and only then does the gateway pause the strategy if asked.

## Events

Subjects are defined once in `platform_events.subjects`. The ones in use:

| Subject | Producer | Consumers |
|---|---|---|
| `market.candle.closed.{symbol}.{interval}` | market-data | api-gateway (dashboard WebSocket), strategy-runner (wakes its tick) |
| `signals.{env}.intent.approved/rejected.{symbol}` | strategy-runner and the portfolio-state watchdog, after `POST /risk/evaluate` approves | paper-execution (approved), audit |
| `orders.{env}.created/filled.{symbol}` | paper-execution (outbox) | risk-engine exposure tracker, audit (fills) |
| `portfolio.{env}.position.updated.{symbol}` | paper-execution (outbox) | portfolio-state |
| `portfolio.{env}.balance.updated` | paper-execution (outbox) | portfolio-state |
| `portfolio.{env}.analytics.updated` | portfolio-state (outbox) | dashboard via gateway |
| `gov.strategy.promoted.{strategy_id}` | strategy-registry (outbox) | audit, notification |
| `gov.kill_switch.engaged/released` | risk-engine | audit, notification |
| `audit.admin.{action}` | api-gateway | audit, notification |
| `research.signal.detected.shadow.{symbol}` | llm-research | nothing in the execution path (advisory) |

Every message is wrapped in `platform_events.envelope.EventEnvelope`, which
carries the environment, correlation and causation ids, and a schema version.
Streams are created by `scripts/setup_nats.py`.

## Authentication

Services that expose sensitive endpoints check a JWT bearer token against the
role → permission map in `platform_security.rbac` (for example `/risk/state`
needs `read:strategies`, the kill switch `control:kill_switch`). All services
share the `SECURITY_JWT_*` settings.

The api-gateway has no user login. It signs every downstream call with a
short-lived token it mints for itself (subject `api-gateway`, role `gateway`),
and that role holds only what the dashboard can ask the gateway to proxy:
reads, the kill switch, risk overrides, backfills and backtests, creating a
strategy at `proposed`, retiring one in the registry, and asking promotion-svc
to advance or approve one on a named backtest run. It cannot write a stage to
the registry itself; promotion-svc reads the evidence and records it. Operator
names reach the audit trail through the gateway's `audit.admin.*` events.
Because the gateway does not authenticate its callers, anyone who can reach
it can use those permissions: it binds to `127.0.0.1`; put it behind your own
authentication before exposing it beyond a private network.

The advisor does not go through the gateway for its own reads. (Its AI-job pick
comes from llm-research-svc's `/control/tasks/advisor`, which, like the rest of
that service's control endpoints, is open on localhost only and carries no
key.) It calls the services directly with a `viewer` token (subject `advisor-agent`) that the operator mints once
with `advisor mint-token` and hands over as `ADVISOR_SERVICE_TOKEN`. The
advisor never holds `SECURITY_JWT_SECRET`: with HS256, whoever has the secret
can mint any role. A viewer holds only read permissions, and the advisor's
HTTP client has no verb but GET.

`advisor serve`, the advisor's HTTP endpoint, must also verify its callers'
tokens (`read:dashboard`). Under HS256 the verifying key is the signing secret,
so that process does hold it; set `SECURITY_JWT_ALGORITHM=RS256` and give it
only `SECURITY_JWT_PUBLIC_KEY` to keep the advisor out of the signing path. Its
conversations are keyed by the caller's subject plus the thread id, so a
thread id alone does not reach someone else's conversation.

The dashboard's Advisor page goes the other way: dashboard → gateway
(`/api/v1/advisor/ask`, `/reply`) → advisor. The gateway's own token proves the
caller (`gateway` already holds `read:dashboard`, so nothing was widened), and
the advisor never forwards it: its reads still use the viewer token. Every
dashboard conversation therefore has the subject `api-gateway`, and threads
are kept apart only by their random id; that suits one operator.

## Data

One PostgreSQL database with TimescaleDB and pgvector. A baseline migration
(`infrastructure/alembic`) creates ten schemas: `audit`, `backtest`,
`evaluation`, `market_data`, `narrative`, `news`, `portfolio`, `research`,
`strategies`, `trading`; later migrations enable pgvector and add `rag` for
the advisor's index. Candle and derivatives tables are hypertables with
compression and retention policies.

## Local stack

`docker compose up -d` starts PostgreSQL, NATS, Redis, Prometheus, Grafana and
Loki; `make migrate` creates the schema; `scripts/run_services.sh` starts the
services. Prometheus scrapes every service's `/metrics`; alert rules live in
`infrastructure/prometheus/alerts.yml`. `docker compose --profile tracing up -d
jaeger` adds an OTLP collector and trace UI (:16686) for services started with
tracing on.

## Decisions

- [ADR-001 — NATS JetStream over Kafka](../adr/001-nats-over-kafka.md)
- [ADR-002 — Mandatory clock abstraction](../adr/002-clock-abstraction.md)
- [ADR-003 — Embeddings for question-answering retrieval](../adr/003-embeddings-for-qa-retrieval.md)
