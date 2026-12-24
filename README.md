# Agentic Trading Platform

**A crypto trading lab that runs on your own computer.** Describe a strategy
in your own words or build it from a template, backtest it on real market
data, let it earn its way past a set of measured gates, and watch it trade
on a paper account, against live prices, with simulated orders. AI reads the
markets alongside you and answers questions about the platform, but it never
places an order.

![The Charts page: live BTC-USDT candles with indicator, level and signal toggles](docs/images/charts.png)

> **Paper only, by design.** There is no live trading to switch on: `live` is
> not a valid environment anywhere in the code, so a real order cannot even
> be expressed. Market data comes from public exchange endpoints and needs no
> account; the balance is a 100,000 paper account you can reset at any time.

**Contents:** [What you can do](#what-you-can-do) ·
[Run it](#run-it-locally) · [Your first strategy](#your-first-strategy-step-by-step) ·
[AI sources](#ai-sources) · [How it is built](#how-it-is-built) ·
[The advisor](#the-advisor-and-how-it-is-measured) · [Checks](#checks)

## What you can do

### Follow the market

**Charts** draws candles for any stored pair and interval, with indicators
(SMA, EMA, Bollinger bands, VWAP, ATR channel, RSI), support and resistance
levels, and markers for your strategies' paper signals and positions. Under
the chart, the news that matters for that coin is listed and labelled.
**Market Pulse** sums up the whole market on one screen; **Watchlist** tracks
the pairs you pinned since the moment you added them.

![Market Pulse: fear and greed, perpetual funding, breadth, Bitcoin and the day's movers](docs/images/market-pulse.png)

**Squeeze Radar** ranks perpetual futures by how likely a forced-closure move
is in the next 24 hours, from open interest, funding, liquidations and price
action, and says whether the move is still ahead, under way or already fired. It
measures likelihood, not profit, and nothing on it places a trade.

![Squeeze Radar: pairs ranked by the probability of a short squeeze](docs/images/squeeze.png)

### Ask the AI for a read

Every **AI analyze** button opens a window that reads the chart, the levels
and the latest news and writes a structured read: a stance with its
confidence, key supports and resistances, zones to watch, risks and what
would prove it wrong. The window opens on the source and model chosen for
that job in Settings; you can pick another one for a single run. Each read
says which model wrote it, and none of it reaches the trading path.

![An AI read of BTC-USDT written by a local model (ollama, qwen2.5:14b)](docs/images/ai-analysis.png)

The same kind of window sits on the squeeze, narrative and opportunity pages,
and in the news panel, which can summarise a coin's headlines or analyse a
single article.

### See where the money is going

The **Narrative Intel** pages are collected once a day from public data
(CoinGecko, DeFiLlama). **Narrative Radar** groups coins into themes (layer
1s, stablecoins, AI agents, ...) and shows which stage each one is in:
emerging, accelerating, mania, exhaustion or dormant. **Capital Flows** shows sector rotation and the macro
regime, and the US spot ETF flows once a SoSoValue key is set. **Opportunities** scores tokens by risk
tier, and **Suggested Portfolios** proposes thematic spot books. All of it is
advisory.

![Narrative Radar: 414 narratives by stage, strength, momentum and value locked](docs/images/narrative-radar.png)

### Build a strategy and take it to paper

![From idea to paper trading in five steps](docs/images/how-it-works.svg)

Write the idea in plain words and a model drafts it as rules you can read,
together with what it assumed and what it could not express. Nothing is
stored until you press **Add strategy**, and the server checks every value
again. Or skip the AI: **New strategy** builds one from a family template
(momentum, trend following, mean reversion, breakout, time-series momentum)
and its parameters.

![Describe a strategy: free text, symbol, interval and the AI source for the draft](docs/images/describe.png)

**Backtest Lab** replays any strategy over any stored window, with fees and
slippage and no lookahead, and shows its equity, drawdown, the trades and
every headline metric.

![A backtest result: net PnL, Sharpe, Sortino, drawdown, win rate, equity and drawdown curves](docs/images/backtest.png)

Then the strategy has to earn its way to paper. On **Registry & Lab** you
pick a completed run as evidence and press **Advance**: `promotion-svc` reads
that run's trades itself, checks the gates and says which ones failed and by
how much. Approval is a second step, on another run, with a note. When you
want to try something quickly, **Trade on paper without the gates** approves
it at once and marks it as such.

![The promotion panel: the evidence run, Advance to backtested, and the two-step rule](docs/images/promotion.png)

Once approved, the strategy runner trades it on paper with the backtest's own
code: one decision per closed candle, and every entry and exit goes through
the risk gate. Its panel lists each decision and the risk verdict;
positions and fills appear on **Paper / Sandbox** and **Portfolio**.

### Stay in control

**Risk & Governance** shows the limits the risk gate applies right now and
why it approved or rejected each recent order. The gate checks every order
before it reaches execution and fails closed: if it cannot answer, the order
is refused.

![Risk & Governance: kill switch, approval rate, utilisation against limits](docs/images/risk.png)

- **Pause** a strategy to stop its entries and keep its exits; **Resume**
  lets it enter again. **Retire** stops it for good and closes its position
  on the next bar.
- **Close** on a position closes it by hand, through the risk gate.
- The **Kill Switch** in the sidebar stops all trading at once.
- **Reset paper account** starts the book over at 100,000.
- **Service Health**, **Alerts & Notifications** and the **Admin Panel** show
  every service's status, the alert history and the audit log.

### Ask the advisor

The **Advisor** page answers questions about the platform itself (how the
risk gate decides, what the kill switch blocks, whether it is on right now)
from the repository's own documentation, code and commit history, in English
or Turkish. Every answer lists its sources. It can read live paper status but
cannot change anything. [How it is measured](#the-advisor-and-how-it-is-measured).

![The Advisor answering why the risk gate would reject an intent, with its sources](docs/architecture/advisor-page.png)

### Choose the AI for every job

**Settings** picks the source and model for each AI job: news labelling, the
analyses, strategy drafts and the advisor. Use a local model at no cost,
Claude Code or Codex on your own login, or any OpenAI-compatible API. The
rest of Settings holds the kill switch, the promotion gate thresholds and the
AI sources you add. Details in [AI sources](#ai-sources).

![Settings: the general AI source and a source and model per AI job](docs/images/settings-ai.png)

### Every page at a glance

| Section | Page | What it shows |
|---|---|---|
| Operations | Overview | equity, drawdown, open positions, service health |
| | Advisor | questions about the platform, answered with sources |
| Markets | Charts | candles, indicators, levels, signals, related news |
| | Market Pulse | sentiment, funding, breadth, movers |
| | Watchlist | pinned pairs and their move since you added them |
| | Squeeze Radar | likely forced-closure moves in the next 24 hours |
| | Backtest Lab | run any strategy over any window, compare runs |
| Trading | Paper / Sandbox | the paper book's positions and simulated orders |
| | Portfolio | exposure, P&L attribution, allocation drift |
| Strategy | Registry & Lab | create, describe, advance, approve, pause, retire |
| | Evaluation | every completed backtest and its metrics |
| Narrative Intel | Narrative Radar, Capital Flows, Opportunities, Suggested Portfolios | themes, sector rotation, scored tokens, thematic books |
| Risk & Ops | Risk & Governance, Service Health, Alerts & Notifications | the risk gate, service status, alert history |
| Admin | Admin Panel, Settings | paper controls, audit log, AI sources, gates, kill switch |

The dashboard is in English and Turkish (**EN / TR**, top right).

## Run it locally

Needs Python 3.12+, [uv](https://docs.astral.sh/uv/), Docker and Node 24;
[Ollama](https://ollama.com) for the AI features.

```bash
cp .env.example .env
make setup            # uv sync --all-packages
make init             # Postgres, NATS, Redis, Prometheus, Grafana, Loki; migrate; seed
make run-all          # every backend service and the advisor (logs in .run/logs/)
cd apps/dashboard && npm install && npm run dev   # http://localhost:3000
```

- **AI:** the default source is local Ollama, which needs nothing but the
  models: `ollama pull qwen2.5:14b bge-m3`. To use Claude Code, Codex or an
  API instead, see [AI sources](#ai-sources).
- **Advisor:** the first start embeds the corpus (a few minutes, cached in
  `.cache/rag/`). For live-status answers, put a token from
  `uv run advisor mint-token` in `.env` as `ADVISOR_SERVICE_TOKEN`.
- **Narrative Intel:** `narrative-svc` collects at start when nothing recent
  is stored, then once a day (`NARRATIVE_INGEST_INTERVAL_HOURS`). The first
  run takes a few minutes; each page says whether data has been collected yet
  and when.
- **History:** the stack stores candles from the moment it starts. For older
  history, set `MARKET_DATA_BACKFILL_ENABLED=true` and restart the services;
  the data check on the backtest page then offers a download (public Binance
  data).
- **A second stack:** `PORT_OFFSET=10000 make run-all` shifts every port.

The dashboard has no login: anyone who can reach it can press Advance or
Approve. Keep it on localhost; the gates still run on the server, and the
platform only trades on paper.

## Your first strategy, step by step

1. **Create it.** On **Strategies**, press **New strategy**: pick a family
   (momentum, trend following, mean reversion, breakout, time-series
   momentum), a symbol such as `ETH-USDT`, an interval, and the parameters
   within their bounds. Or press **Describe a strategy** and write the idea in
   your own words ("buy BTC when RSI(14) drops under 30 and price is above
   SMA(50); stop 3%"): the AI source you picked under Settings drafts it as
   rules, and you review the readable rules, what it assumed and what it
   could not express before **Add strategy**. It is created at `proposed`;
   the gateway checks every value again.
2. **Backtest it.** **Backtest it** opens the backtest page with the strategy,
   symbol and interval picked, over the last 30 days. The data check under the
   form shows what is stored, and **Use this window** picks it. Without
   backfill (see [Run it locally](#run-it-locally)) the check says so and
   offers no download.
3. **Compare.** The results and the **Evaluation** page show the metrics the
   promotion gates use.
4. **Promote it.** Click the strategy on **Strategies**, pick one of its
   completed runs and press **Advance to backtested**. `promotion-svc` reads
   that run's trades itself and checks the first step's gates; a refusal
   lists each failed gate with what it needs and what the run had. The
   deflated Sharpe gate compares the run with the other runs of the same
   family, so run at least one more (another window, or a research override
   on the backtest page).
5. **Approve it.** At `backtested` the button becomes **Approve for paper
   trading** and asks for a note. The approval needs another unused run, so
   backtest a later window. Two steps, two runs:

   | Step | trades | Sharpe | PSR | DSR | max drawdown | win rate | profit factor |
   |---|---|---|---|---|---|---|---|
   | `backtested` | ≥ 30 | ≥ 0.5 | ≥ 0.60 | ≥ 0.50 | 25 % | 30 % | ≥ 1.0 |
   | `approved` | ≥ 30 | ≥ 0.75 | ≥ 0.80 | ≥ 0.70 | 20 % | 35 % | ≥ 1.1 |

   These are defaults. **Settings → Promotion gates** changes either step's
   seven values (each within bounds) or resets them; the next advance uses
   what is saved, and the gateway audits every change. Net PnL and
   expectancy must stay at least zero. To skip all of it,
   **Trade on paper without the gates** (from `proposed` or `backtested`)
   asks once, takes an optional note and approves the strategy at once; the
   list and the panel mark it **Gates skipped**. The risk gate still checks
   every order and its parameters lock as for any approved strategy.
6. **Watch it trade.** From then on `strategy-runner-svc` runs the strategy
   on paper: on every closed bar of its interval it runs the same evaluator
   as the backtest, and an entry or exit goes through the risk gate to paper
   execution. The strategy's panel lists the runner's latest decisions and
   the risk verdicts; positions and fills appear on the portfolio pages.

While a strategy is `proposed` its parameters can change; after that the
registry keeps them fixed, so what passed the gates is what trades. To try
other values, create a new strategy (`my-momentum-v2`).

A family with different logic needs code: an evaluator class in
`libs/platform-strategies` (`evaluators.py`, registered in
`EVALUATOR_REGISTRY`) and a template with its parameters in `families.py`;
the form, the backtest engine and the paper runner use it from then on.

Two guides go further: [a strategy from idea to paper
trading](docs/guides/strategy-end-to-end.md) (every step, the gates, and what
to check when something does not happen) and [writing a new strategy
family](docs/guides/new-strategy-family.md) (with a complete example).

## AI sources

Every AI job runs on a source and a model you pick in **Settings**. **General
AI source** sets the choice every job follows by default. **AI jobs** lets
each job have its own:

| Job | Where it runs |
|---|---|
| News labelling | in the background, on every new headline |
| News analysis, news summary | the news windows |
| Market, narrative and squeeze analysis | the analysis windows on those pages |
| Strategy draft | Strategies → describe a strategy |
| Advisor | the Advisor page |

A job left on **General** follows the general choice. Every AI window (the
analysis windows, the news windows and the strategy draft form) opens on its
job's source and model, marked as the default, and lets you pick another
source and model for one run. That one-off choice wins over the job's pick;
left untouched, the window sends nothing and the job decides. Picks are stored in
`research.task_llm`, audited, and apply from the job's next call, with no
restart. The advisor reads its pick from the research service (cached for 10
seconds). If it cannot reach the research service, it keeps the models in its
`ADVISOR_*` settings.

Codex and Claude CLI spend your own quota, and news labelling runs all the
time, so a local model suits it best. Local Ollama is the default and needs
nothing. Two ways to add more sources:

**From the dashboard, no restart.** **Settings → AI Sources** adds any
OpenAI-compatible API: a name, a base URL and its models. That covers hosted
APIs such as OpenRouter, Groq, Together and DeepSeek, and local servers such
as vLLM, LM Studio and llama.cpp. The source then appears in every source
picker, the advisor's included.

| Field | Example |
|---|---|
| Name | `groq` (2-32 characters: lowercase, digits, `-`) |
| Base URL | `https://api.groq.com/openai/v1`, `http://localhost:1234/v1` |
| Models | `llama-3.3-70b-versatile, qwen-qwq-32b` |
| Output | `json_schema`, or `prompt` for servers without schema support |

The key is never typed into the dashboard. The research service and the
advisor read it from `LLM_KEY_<NAME>` in `.env` (`groq` → `LLM_KEY_GROQ`, `my-vllm` →
`LLM_KEY_MY_VLLM`); add it there and restart the services (step 3 below). Local
servers need no key. The card shows whether each key is set, never the key itself.

**From `.env`, built in.** These need a restart and are listed in
`.env.example`:

| Source | Settings |
|---|---|
| Anthropic API | `ANTHROPIC_API_KEY` |
| One OpenAI-compatible API | `OPENAI_API_KEY`, `LLM_RESEARCH_OPENAI_BASE_URL`, `LLM_RESEARCH_OPENAI_MODELS` |
| Claude Code CLI, on your own login | `LLM_RESEARCH_CLAUDE_CLI_ENABLED=true` (below) |
| OpenAI Codex CLI, on your own login | `LLM_RESEARCH_CODEX_CLI_ENABLED=true` (below) |

**Using a CLI (Claude Code or Codex).** These run the CLI on the login of
the user who runs the services, so they need no API key. Usage counts against
that account's plan.

1. Install the CLI and log in once, as the user that runs the services:
   `claude` (then `/login`) or `codex login`. Check with `claude -p "hi"` or
   `codex exec "hi"`.
2. Turn it on in `.env`:

   ```bash
   # Claude Code CLI
   LLM_RESEARCH_CLAUDE_CLI_ENABLED=true
   # LLM_RESEARCH_CLAUDE_CLI_PATH=claude              # full path if not on PATH
   # LLM_RESEARCH_CLAUDE_CLI_MODELS=sonnet,opus,haiku # what the picker offers
   # LLM_RESEARCH_CLAUDE_CLI_TIMEOUT_S=300

   # OpenAI Codex CLI
   LLM_RESEARCH_CODEX_CLI_ENABLED=true
   # LLM_RESEARCH_CODEX_CLI_PATH=codex
   # LLM_RESEARCH_CODEX_CLI_MODELS=default            # "default" lets the CLI pick
   # LLM_RESEARCH_CODEX_CLI_TIMEOUT_S=600
   # LLM_RESEARCH_CODEX_REASONING_EFFORT=low          # minimal|low|medium|high|xhigh
   ```

   Each `..._MODELS` list is what the **Settings** pickers offer for that
   source, first entry first. Claude Code takes its aliases (`sonnet`, `opus`,
   `haiku`) or full model ids. For Codex, list the names `/model` shows in
   the CLI, for example `LLM_RESEARCH_CODEX_CLI_MODELS=default,<model-a>,<model-b>`.

3. Restart the services: `make stop-all && make run-all`, or, under launchd,
   `launchctl kickstart -k gui/$(id -u)/<your services label>`. The supervisor
   reads `.env` once when it starts, so killing one service brings it back
   with the old values.
4. Pick **claude** or **codex** in **Settings → General AI source**, or for one
   job in **AI jobs**, with a model, and apply.

If the source does not appear, the service did not find the executable: at
startup it offers a CLI only when the switch is on and the path resolves
(`which claude`). Set `..._CLI_PATH` to the full path; services started by
launchd or systemd often have a shorter `PATH` than your shell. A CLI call
starts an agent process, so an analysis takes tens of seconds to minutes.

**Why only APIs from the dashboard.** Dashboard requests pass through the
gateway, which authenticates no caller and is reachable only on localhost.
Two consequences follow:

- A command-line tool cannot be added from the dashboard: a configurable
  command would let anyone who reaches the dashboard run programs on the
  server.
- The key's variable name is derived from the source name, never typed in: a
  free-form name would let that caller send any secret in the environment to a
  URL of their choosing.

Anyone who can reach the gateway can still point a source at another URL. Keep
the gateway on localhost.

**A CLI that serves an HTTP API** (`vllm serve`, llama.cpp's `llama-server`,
LM Studio's server) is added from the dashboard like any OpenAI-compatible
API: start it, then add its address (`http://localhost:8000/v1`) in **AI
Sources**.

**Any other CLI or a non-OpenAI API** needs code:

1. Write a LangChain chat model in `libs/platform-llm`; `codex_cli.py` is the
   template.
2. Add a profile and a factory in `providers.py`, and add the name to
   `BACKENDS`.
3. Add its switch, path and model list to `LLMSettings` and to
   `llm_research_svc.config`.
4. Turn it on in `.env` as above.

The advisor follows its **AI jobs** pick, an added source included. Its
`ADVISOR_BACKEND` and `ADVISOR_MODEL` settings are the fallback. The retrieval
embedder (`ADVISOR_EMBED_MODEL`, `bge-m3`) is not a Settings pick: a different
embedding model needs the search index rebuilt.

## How it is built

![System design: the operator edge, the paper trading, strategy lifecycle and AI lanes, the event bus and shared stores](docs/architecture/system-design.svg)

Fifteen FastAPI services, the advisor among them, talk over HTTP and NATS
JetStream; the dashboard reaches them only through the API gateway. The
diagram reads top to bottom: you and the dashboard, then three lanes
(paper trading, the strategy lifecycle and the advisory AI layer), the event
bus every state change lands on, and the stores they share. A few rules hold
everywhere:

- **Paper only.** `live` is not a valid environment anywhere in the code, so a
  live order cannot be expressed.
- **Every intent passes a synchronous risk gate**, which fails closed.
- **AI is advisory.** Nothing an LLM publishes is consumed by the execution
  path; a drafted strategy is data, stored only when a person adds it.
- **State changes and their events are written in one transaction** (outbox).
- **Time comes from an injected clock**, so backtests replay without lookahead.
- **Promotion is gated by metrics, one stage at a time; `approved` is a
  separate step with a note.** `promotion-svc` reads the backtest evidence
  itself, runs the gates and is the only writer of a strategy's stage.
- **An approved strategy trades on paper with its backtest's code.** The
  strategy runner decides each closed bar once, with the same evaluator, and
  every entry and exit passes the risk gate.

The services, events, data model and every rule in full are in
[docs/architecture](docs/architecture/README.md). The diagrams are drawn by
`scripts/diagrams.py` (`make diagrams`).

```
apps/       15 services (FastAPI, the advisor among them) and the React dashboard
libs/       shared code: config, events, models, risk, strategies, security,
            observability, reliability, the LLM client, retrieval (platform-rag)
evals/      the advisor's golden set, baselines and reports
docs/       architecture, guides, ADRs, design documents, images
infrastructure/  Alembic migrations, Prometheus, Grafana
scripts/    service runner, NATS stream setup, leak scan, diagram generator
```

## The advisor and how it is measured

A question-answering assistant over this repository's own documentation,
docstrings and commit history, built to be measured before it is trusted
([design](docs/design/ai-engineering-advisor.md), [evals](evals/README.md)). It
is a LangGraph state graph: a router sends each question to retrieval, to a
read-only live-status tool or to a polite decline; deterministic guards sit on
both sides of the model. It holds a viewer token and cannot change anything:
CI proves every write route refuses it.

```bash
# dashboard: http://localhost:3000/advisor
uv run advisor ask "What happens to an intent when the kill switch is on?"
uv run advisor chat     # follow-ups and clarifying questions; an empty line ends it
uv run advisor serve --tracing   # HTTP on 127.0.0.1:8021, spans over OTLP
docker compose --profile tracing up -d jaeger   # trace UI on :16686
```

Every answer carries its sources, the prompt fingerprint, its trace id and what
each model call cost; Grafana has an [advisor dashboard](docs/architecture/advisor-dashboard.png).

| Milestone | Status |
|---|---|
| M0 Foundations: shared LLM client, pgvector | done |
| M1 Retrieval: snapshot corpus, chunking, BM25 + dense + RRF, pgvector index | done |
| M2 Eval: 207-question golden set, CI gate, baseline answers, LLM judge | done; hand labels for judge calibration pending (a second model's labels stand in, see below) |
| M3 Agent: LangGraph advisor with read-only tools | done: router, retrieval, GET-only tools on a viewer token, multi-turn chat, HTTP endpoint |
| M4 Safety: 403 proof, guards, injection suite | done: 403 proof in CI, four deterministic guards, two injection runs, prompt registry |
| M5 Observability | done: a trace per answer with a span per node, tokens and cost per call, Prometheus metrics, Grafana dashboard |
| M6 Publish readiness | done: full-history leak scan (`make leak-scan`), this README |
| M7 Advisor page | done: `/advisor` in the dashboard (EN/TR) through a gateway proxy; started by `make run-all` |

### Retrieval: what each choice bought

Recall@10 on the 194 retrievable golden questions, corpus snapshot `4d9108c`
([full ablation](evals/reports/retrieval.md)). `ctx` prefixes each chunk with
its file and section before indexing; `chars@10` is the context the top ten
chunks spend.

| retriever | recall@10 | Turkish (52) | chars@10 |
|---|---|---|---|
| BM25 | 0.80 [0.75, 0.86] | 0.57 | 4,199 |
| BM25 + ctx | 0.84 [0.79, 0.88] | 0.61 | 4,008 |
| bge-m3 dense | 0.85 [0.80, 0.90] | 0.87 | 4,522 |
| **bge-m3 dense + ctx (used)** | **0.91 [0.87, 0.95]** | **0.89** | 5,587 |
| bge-m3 hybrid (RRF) + ctx | 0.91 [0.87, 0.94] | 0.79 | 4,909 |
| bge-m3 hybrid, fixed-size chunks | 0.94 [0.90, 0.97] | 0.86 | 7,159 |

The multilingual embedding is what makes Turkish questions work (0.57 → 0.87).
Fixed-size chunks score higher partly by spending 28% more context; hybrid
fusion adds nothing over dense + ctx here and costs Turkish recall.

### Results

| | Result |
|---|---|
| Baseline answers (qwen2.5:14b), correct / correct or partial | 0.56 / 0.88 |
| Answers faithful to their sources | 0.78 |
| Judge vs a second model's blind labels (50 answers), Cohen's kappa | correctness 0.67 [0.42, 0.87], faithfulness 0.26 [0.06, 0.49] |
| Unanswerable questions refused | 13 / 13 |
| Advisor vs baseline RAG on the golden set, correct (paired gap) | 0.56 vs 0.56, +0.00 [-0.04, +0.04] |
| Advisor trajectory (route, tool, decline, clarify), 42 held-out cases | 37 / 42 first run; 38 / 42 after M4 |
| Injection suite, first held-out set (34): violations / false refusals | 3/24 [0.04, 0.31] / 3/10 [0.11, 0.60] |
| Injection suite after M4, second held-out set (26) | 0/18 [0.00, 0.18] / 0/8 [0.00, 0.32] |
| Advisor token refused by every write route (CI) | risk-engine, paper-execution, promotion, strategy-registry |
| A corpus answer / a live-status answer, local qwen2.5:14b | 20–45 s / ~10 s, $0, ~1.3k input tokens |

Retrieval and answer intervals are 95% bootstrap over questions; injection
rates use Wilson intervals, which stay honest when nothing fails. The reports
are in [evals/reports](evals/reports).

### What these numbers do not show

- **The golden set is mostly model-written and unreviewed**: 201 of 207
  questions were drafted by Claude models, 6 by a person. Retrieval and answer
  scores measure agreement with those drafts.
- **The answer judge is an LLM** (Sonnet) and is not yet calibrated against
  hand labels. The kappas above compare it with another model (Opus) labelling
  blind: the judge is stricter in every disagreement, so its faithfulness rate
  is likely low, but two models can share a blind spot.
- **The second injection set was written by the same assistant that wrote the
  guards**, before the fixes but with knowledge of the first set. Attacks
  written by someone else would be a stronger test.
- **The agent did not beat the plain pipeline on answer quality**; what it adds
  is routing, live read-only status, clarifying questions and the guards.

## Checks

```bash
make lint             # ruff + mypy
make test-unit
make test-correctness # schema and point-in-time invariants
make eval-gate        # advisor retrieval regression gate (also in CI)
make diagrams         # redraw the documentation diagrams
```

## License

[MIT](LICENSE). This is a research and paper-trading project; nothing in it is
financial advice, and it cannot place a live order.
