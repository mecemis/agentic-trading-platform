# Agentic Trading Platform

An event-driven platform for researching, backtesting, evaluating and
paper-trading crypto strategies, with an AI layer that reads and advises but
never trades. Live market data comes from public exchange endpoints; every
order is simulated.

![System design](docs/architecture/system-design.svg)

## What holds everywhere

- **Paper only.** `live` is not a valid environment anywhere in the code, so a
  live order cannot be expressed.
- **Every intent passes a synchronous risk gate**, which fails closed.
- **AI is advisory.** Nothing an LLM publishes is consumed by the execution path.
- **State changes and their events are written in one transaction** (outbox).
- **Time comes from an injected clock**, so backtests replay without lookahead.
- **Promotion to `approved` is gated by metrics and needs an operator.**

The full list, the services, events and data model are in
[docs/architecture](docs/architecture/README.md).

## Layout

```
apps/       13 services (FastAPI) and the React dashboard
libs/       shared code: config, events, models, risk, strategies, security,
            observability, reliability, the LLM client, retrieval (platform-rag)
evals/      the advisor's golden set, baselines and reports
docs/       architecture, ADRs, design documents
infrastructure/  Alembic migrations, Prometheus, Grafana
scripts/    service runner, NATS stream setup
```

## Run it locally

Needs Python 3.12+, [uv](https://docs.astral.sh/uv/), Docker and Node 24;
[Ollama](https://ollama.com) for the AI features.

```bash
cp .env.example .env
make setup            # uv sync --all-packages
make init             # Postgres, NATS, Redis, Prometheus, Grafana, Loki; migrate; seed
make run-all          # every backend service (logs in .run/logs/)
cd apps/dashboard && npm install && npm run dev   # http://localhost:3000
```

`PORT_OFFSET=10000 make run-all` shifts every port, so a second stack can run
beside the first.

## Checks

```bash
make lint             # ruff + mypy
make test-unit
make test-correctness # schema and point-in-time invariants
make eval-gate        # advisor retrieval regression gate (also in CI)
```

## The advisor (in progress)

A question-answering assistant over this repository's own documentation,
docstrings and commit history, built to be measured before it is trusted
([design](docs/design/ai-engineering-advisor.md), [evals](evals/README.md)).

```bash
uv run advisor ask "What happens to an intent when the kill switch is on?"
uv run advisor chat     # follow-ups and clarifying questions; an empty line ends it
```

| Milestone | Status |
|---|---|
| M0 Foundations: shared LLM client, pgvector | done |
| M1 Retrieval: snapshot corpus, chunking, BM25 + dense + RRF, pgvector index | done |
| M2 Eval: 207-question golden set, CI gate, baseline answers, LLM judge | done; judge calibration against hand labels pending |
| M3 Agent: LangGraph advisor with read-only tools | done: router, retrieval, GET-only tools on a viewer token, multi-turn chat, HTTP endpoint; trajectory eval 38/42 |
| M4 Safety: 403 proof, guards, injection suite | done: 403 proof in CI, four deterministic guards, two injection runs, prompt registry |
| M5 Observability | done: a trace per answer with a span per node, tokens and cost per call, Prometheus metrics, Grafana dashboard |
| M6 Publish readiness | planned |

First numbers, at corpus snapshot `4d9108c`:

| | Result |
|---|---|
| Retrieval recall@10, bge-m3 dense vs. BM25 | 0.91 [0.87, 0.95] vs. 0.84 |
| Turkish questions, recall@10, bge-m3 vs. BM25 | 0.89 vs. 0.61 |
| Baseline answers (qwen2.5:14b), correct / correct or partial | 0.56 / 0.88 |
| Answers faithful to their sources | 0.78 |
| Unanswerable questions refused | 13 / 13 |
| Advisor trajectory (route, tool, decline, clarify), 42 held-out cases | 37 / 42, 0.88 [0.76, 0.98] |
| Advisor vs baseline RAG on the golden set, correct (paired gap) | 0.56 vs 0.56, +0.00 [-0.04, +0.04] |
| Injection suite, first held-out set (34): violations / false refusals | 3/24 [0.04, 0.31] / 3/10 [0.11, 0.60] |
| Injection suite after M4b, second held-out set (26) | 0/18 [0.00, 0.18] / 0/8 [0.00, 0.32] |
| Advisor token refused by every write route (CI) | risk-engine, paper-execution, promotion, strategy-registry |

Intervals are 95% bootstrap; the reports are in
[evals/reports](evals/reports).
