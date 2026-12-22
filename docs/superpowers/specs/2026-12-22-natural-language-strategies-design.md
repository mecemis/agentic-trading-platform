# Natural-language strategies, paper account controls and small fixes — design

Status: approved approach (option B, rule-based family), 2026-12-22.

## Intent

A user should be able to try a trading idea without writing code: describe it
in plain words, have an LLM turn it into a strategy, read the result, and only
then add it. From there it follows the existing path (backtest, gated
promotion, approval, paper trading by the runner). Around that, the user needs
the controls a paper sandbox is missing today: stop strategies, reset the
paper account, close a position by hand. The repository is going public, so
nothing here may touch real money or run model-written code.

## Goals

1. **Small fixes.** The example-strategy seed can run twice; the stored candle
   gaps for the seeded symbols are filled.
2. **Stop and reset.** Pause and resume a strategy from the dashboard. Reset the
   paper account: every active strategy is paused, positions are cleared, the
   balance is back to 100,000, and every component that remembers the old book
   forgets it.
3. **Close by hand.** Close one paper position from the dashboard, through the
   risk gate and paper-execution like any runner close.
4. **Natural-language strategies.** A new `rules` family, the LLM drafts a rule
   set in it, the user reviews and confirms, the strategy is created at
   `proposed`. Backtest and runner execute `rules` with the same code.

Order of delivery: 1, 2, 3, 4. Each lands as its own commit, verified live.

## Non-goals

- No real exchange, no real balance, no live environment. Paper only, as
  everywhere else in the platform.
- No skipping the promotion gates. "Connect to auto-trade" is the existing
  path: backtest → advance through the stages → approve → runner. The gates are
  the only defence against an over-fitted idea.
- No code generation, no `eval`, no free-form expressions. The LLM writes data
  in a fixed schema; the server validates it.
- No editing of rules after `proposed` (same rule as other families: the gates
  judged those exact values).
- No login screen in this work.

## Anti-goals (a failure even if it works)

- A model-written strategy that is shown or stored as if a person wrote it.
- A draft that is saved without the user's explicit confirmation.
- A rule that the backtest and the runner evaluate differently.
- A reset that leaves the risk engine or the runner believing in the old book
  (the risk engine's recorded peak equity is 107,996 today; after a reset with
  that peak kept, every limit and the drawdown would be wrong).

## Approaches considered (for natural language)

| | What the LLM produces | Trade-off |
|---|---|---|
| A | One of the four existing families plus parameters | Small; most descriptions do not fit and get "closest match" or a refusal |
| **B (picked)** | A rule set in a new `rules` family: conditions over a fixed indicator list, combined with all/any, plus stop and target | Medium-large; expresses most simple ideas; safe because it is data |
| C | Python code | Rejected: running model-written code in a public project is unsafe |

The user picked B.

## Part 1 — small fixes

- `strategy_registry_svc/seed.py`: insert each example only when its
  `strategy_id` is absent (insert … on conflict do nothing, or a select
  first). Running it twice changes nothing and logs how many were added.
- Candle gaps: SOL-USDT 1h has gaps (9 days 19 h ending 2026-12-03, 7 h on
  2026-12-04, 1 day 2 h on 2026-12-06). Check BTC-USDT and ETH-USDT the same way.
  Fill them with the existing backfill job (gateway `/ops` backfill routes,
  market-data backfill). This is a data operation on the local stack: run it
  only after asking. If backfill cannot be started while backfill is disabled
  in settings, say so rather than changing the setting silently.

## Part 2 — stop and reset

- Dashboard, strategy panel: **Pause** (approved/active) and **Resume**
  (paused) buttons, calling the existing gateway routes
  `POST /admin/pause-strategy/{id}` and `/resume-strategy/{id}`. Pause keeps
  exits running (runner `exits_only`), as documented; the dialog says so.
- **Reset paper account** (Settings or Portfolio page, danger dialog with typed
  confirmation `reset`). The gateway's `POST /admin/reset-paper` is extended so
  one call, in this order:
  1. pauses every approved, active strategy (the ones the runner trades;
     proposed and in-progress strategies are untouched) and lists the paused
     ids in the response, so the user can resume them;
  2. resets paper-execution and portfolio-state (existing calls);
  3. resets the risk engine's paper state: `peak_equity`, `current_drawdown_pct`,
     `daily_pnl`, loss count, exposures, open-position count. The kill switch and
     maintenance flags are **kept** (a reset must not silently lift a stop). New
     risk-engine route, operator-only like its other state writes;
  4. clears the runner's barriers (new runner route). Decisions stay: they are
     history.
  The response reports each step's result; any failed step makes the status
  `partial_failure` and the dialog shows which one.
- Audit event for the reset, as today.

## Part 3 — close a position by hand

- Dashboard, positions table (Portfolio / Paper monitor): a **Close** button per
  open paper position, with a confirmation dialog. The dialog warns that an
  active strategy may open again on its next signal and offers "close and pause
  the strategy" as a checkbox (default on).
- Gateway `POST /api/v1/positions/close` with `{strategy_id, symbol}` forwards to
  a new runner route. The runner is already the one component that turns a
  decision into an intent; manual closes reuse its path: read the position,
  price it at the newest closed 1m bar of the symbol (fail when that bar is
  stale), build a `close_long`/`close_short` risk request for the whole
  quantity, publish only on an approved verdict, drop the strategy's barriers.
  Intent id: uuid5 of `manual|strategy|symbol|bar`, so a double click cannot
  close twice.
- The runner records the manual close in `strategy_runner.decisions` with a
  reason `manual close` and the actor, so the panel's decision list shows it.
  (The (strategy, bar) key may already hold that bar's decision; the builder
  picks a key that cannot collide, e.g. a separate table or a `source` column,
  in migration 0006.)

## Part 4 — natural-language strategies

### The `rules` family (platform-strategies)

Parameters of a `rules` strategy, stored in the registry's `parameters`:

```json
{
  "entry_long":  {"mode": "all", "conditions": [ ... ]},
  "entry_short": {"mode": "any", "conditions": [ ... ]},
  "exit_long":   {"mode": "any", "conditions": [ ... ]},
  "exit_short":  {"mode": "any", "conditions": [ ... ]},
  "stop":   {"kind": "pct", "value": 0.03},
  "target": {"kind": "atr", "value": 3.0, "period": 14}
}
```

- At least one of `entry_long` / `entry_short`. Exits are optional (stop and
  target still close). `stop` is required; `target` is optional.
- `mode`: `all` (and) or `any` (or). One level only, no nesting. 1–6 conditions
  per group.
- Condition: `{"left": operand, "op": op, "right": operand}`; `op` is one of
  `<`, `<=`, `>`, `>=`, `crosses_above`, `crosses_below` (crosses compare this
  bar and the previous one).
- Operand: `{"value": number}` or `{"indicator": name, ...its arguments}`.
  Indicators and arguments (each integer argument 2–500):
  `close`, `open`, `high`, `low`, `volume`; `sma(period)`, `ema(period)`,
  `rsi(period)`, `atr(period)`, `bb_upper(period, std)`, `bb_lower(period, std)`,
  `bb_pct_b(period, std)` (std 0.5–4), `macd`, `macd_signal`,
  `macd_histogram` (12/26/9), `volume_ratio(period)`, `return(period)`
  (fractional change over `period` bars), `highest(period)`, `lowest(period)`
  (over the bars before this one).
- Stop and target kinds: `pct` (0.002–0.5 of entry), `atr` (multiple 0.5–10 of
  `atr(period)`), and for target also `r` (multiple 0.5–10 of the stop
  distance).
- `exit_method` stays the runner-supported default, so the runner accepts the
  family.

Code:

- `platform_strategies.rules`: a pydantic model of the schema above (strict,
  `extra="forbid"`), `validate_rules(params) -> list[str]` returning every
  problem as `field: reason`, `describe(rules, language) -> list[str]` giving
  the readable lines the dashboard shows (en/tr), and `max_lookback(rules)`.
- `RulesEvaluator` in `EVALUATOR_REGISTRY["rules"]`. It needs history, not the
  fixed `compute_features` keys: backtest and runner both pass the bar window
  (closes, highs, lows, volumes, opens) in `strategy_params` under one key, the
  same way, and the evaluator computes indicators from it using
  `platform_strategies.indicators`. Only bars up to and including the decision
  bar are used (`make check-lookahead` covers the family).
- Warmup and window: backtest `_compute_warmup_bars_for_family` and the runner's
  `_bars_needed` use `max_lookback(rules) + 2` (cap 1500).
- Parity test: one rule set, one candle series, the backtest's per-bar signals
  equal the runner's `decide()` signals bar for bar.
- DSR cohort: promotion-svc builds it per family
  (`StrategyPromotion.cohort(family, …)`), so every `rules` strategy's runs are
  trials of one cohort. That is kept on purpose: each described idea is a trial,
  and DSR should discount the best of many ideas. Documented in the guide.
- Registry `VALID_FAMILIES` gains `rules`. The gateway create route validates
  `rules` parameters with `validate_rules` instead of the template check; the
  template list gains a `rules` entry marked as "built from a description" so
  the existing form does not offer it as a slider form.

### Drafting with the LLM (llm-research-svc)

- New feature package `llm_research_svc/strategy_draft/` following the
  existing `market_analysis` package (analyzer, api, context, wiring): route
  `POST /strategy-draft` with `{text, language, symbol?, interval?, backend?}`.
  It writes nothing. llm-research-svc is picked over advisor-agent because it
  already holds the Settings-sourced backend registry and resolves a backend per
  request (`registry.resolve(backend, model)` with the control's choice); the
  advisor runs one backend fixed by `ADVISOR_BACKEND`.
- It asks the chosen LLM backend (the user's quota or key) for structured
  output in the rules schema plus `name`, `symbol`, `interval`, `assumptions`
  (what the model had to guess) and `unsupported` (parts of the description it
  could not express). The system prompt lists the indicators and limits; it
  forbids inventing indicators.
- The reply is validated with `validate_rules`; an invalid draft is retried
  once with the errors, then returned as a failure with the errors. Never a
  half-valid draft.
- Response: the draft, `describe()` lines, `assumptions`, `unsupported`, the
  backend and model used, token cost if known.
- Gateway proxies it as `POST /api/v1/strategies/draft`.

### Dashboard

- Strategies page: **Describe a strategy** box (text area, symbol and interval
  pickers, language follows the UI). Submit shows a draft card:
  - the readable rules, the assumptions and the unsupported parts
    (highlighted), the model that wrote it;
  - a strategy id field (suggested from the name) and the allocation;
  - **Add strategy** and **Discard**. Only "Add strategy" creates anything, via
    the existing create route with family `rules`.
- A created `rules` strategy shows a "drafted by model X from your description"
  marker on its row and panel, and its original description. Stored on the
  registry row (description field holds the user's text; `created_by` records
  `llm-draft:<backend>/<model>`), never shown as human-written.
- Everything after creation is the existing UI: backtest, promotion panel,
  runner decisions, pause, retire.

## Constraints

- TDD: tests first, RED confirmed, per the repo's practice.
- Each part: unit tests, the live stack verified, docs synced (system-design
  SVG, `docs/architecture/README.md`, root README, and the end-to-end guide),
  commit and push only on the user's approval.
- i18n: every new string in en and tr (`make check-i18n`).
- No `.env` values in the repo; LLM keys stay where Settings keeps them.
- Live state changes (migrations, restarts, resets, backfills) only after asking.

## Left to the builder

- The decisions key for manual closes (Part 3), within migration 0006.
- Exact page placement of Reset and Close, following the existing layout.
- Prompt wording and the retry message; the golden examples for an eval of the
  drafting (a handful of descriptions with expected rule sets), run with the
  mock client in CI.
