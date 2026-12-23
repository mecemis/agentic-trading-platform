# A strategy from idea to paper trading

This walks one strategy through the whole platform from the dashboard: create
it, backtest it, promote it stage by stage, approve it, and watch the paper
runner trade it. Nothing here needs code or a terminal once the stack is
running. Everything is paper: `live` is not a valid environment anywhere.

Ports below are the base ports; `PORT_OFFSET` shifts all of them.

## 0. Before you start

- Start the stack (`scripts/run_services.sh`; see the root
  [README](../../README.md#run-it-locally)) and open the dashboard on `:3000`.
  **Overview** shows every service's health.
- The stack stores candles from the moment market-data starts. A strategy on
  `1h` needs a few weeks of history for its gates; for older history set
  `MARKET_DATA_BACKFILL_ENABLED=true` in `.env`, restart the services
  (`make stop-all && make run-all`), and backfill from the backtest page's data check (public Binance data).
- The dashboard has no login. Keep it on localhost.

## 1. Create

**Strategies → New strategy.** Pick a family, a symbol (`ETH-USDT`), one
interval, the parameters within their bounds and a maximum allocation (the
share of paper equity one entry may use; 10 % is what backtests assume, and
the risk gate refuses any position above `RISK_ENGINE_MAX_POSITION_PCT`, 10 %
of equity by default). The
strategy id is yours to choose: end it with a version, `my-breakout-v1`.

The strategy starts at `proposed`. While it is there you can still change its
parameters; from the next stage on they are fixed, because the gates judged
backtests of exactly those values. To try other values, create
`my-breakout-v2`.

### Or describe it

**Strategies → Describe a strategy.** Write the idea in your own words, pick
the symbol and interval, and press **Draft rules**. The AI source chosen under
**Settings** (your API key or CLI) turns it into a rule set: entry and exit
conditions on indicators from a fixed list, a stop and an optional target.
The draft shows:

- the rules as plain lines ("Long when RSI(14) < 30 and close > SMA(50)");
- what the model assumed (a stop you did not give, a period);
- what it could not express, highlighted.

Nothing is stored until you press **Add strategy**; **Discard** drops it. The
strategy is created at `proposed` like any other, keeps your text as its
description, and is marked "Drafted by <model> from a description". From there
it is backtested, promoted and approved as below. If the model's rules are not
valid even after one retry, the draft lists the problems instead and offers no
Add.

The shortest window a rule can use is one closed 1m candle. The runner decides
on closed candles, about 20–25 seconds after each one closes, and fills on
paper. "BTC rose 1% in the last 2 seconds" cannot be expressed: the draft uses
`return(1) > 0.01` on 1m and says so under what it could not express, never
rounding silently.

All `rules` strategies share one deflated-Sharpe cohort: each described idea
is a trial, and the DSR gate discounts the best of many tries.

## 2. Backtest

**Backtest it** on the strategy's row opens the backtest page with the
strategy, symbol and interval picked. The data check under the form shows the
stored window; **Use this window** picks it. Run it.

A run that uses the strategy's own parameters is *evidence*. A run with a
research override (other parameter values) is not, but it still counts as a
variant the family has tried, which the deflated Sharpe gate needs (step 3).

## 3. Two steps to paper trading

`proposed → backtested → approved`. Strategies left at an older stage from
the earlier, longer path (`walk_forward`, `wf_validated`, `sandbox`,
`sb_validated`, `shadow`, `sh_validated`) go straight to approval next.

Click the strategy on **Strategies**. The panel shows the stage, the next
stage and the evidence so far. Pick a completed run and press **Advance to
backtested**. promotion-svc fetches that run's trades itself and checks the
step's gates. A refusal lists each failed gate with its threshold and the
run's value, and nothing is stored.

What each run must be:

| Rule | Why |
|---|---|
| a completed run of this strategy, with its own parameters | the gates judge the definition that will trade |
| on a symbol and interval the strategy trades | evidence on another market says nothing about this one |
| not used for the earlier step | the approval is "passed again on a new window" |

So backtest a later window for the approval. The **deflated Sharpe** gate
compares the run with the other runs of the same family (up to 30), so the
first strategy of a family needs at least one more run: another window, or a
research override.

Default gates (`evaluation_svc.metrics.GATE_TIERS`):

| Step | trades | Sharpe | PSR | DSR | max drawdown | win rate | profit factor |
|---|---|---|---|---|---|---|---|
| `backtested` (research tier) | ≥ 30 | ≥ 0.5 | ≥ 0.60 | ≥ 0.50 | 25 % | 30 % | ≥ 1.0 |
| `approved` (forward tier) | ≥ 30 | ≥ 0.75 | ≥ 0.80 | ≥ 0.70 | 20 % | 35 % | ≥ 1.1 |

Both steps also ask for a non-negative net PnL and expectancy. They are
generic starting points, not tuned values.

**Settings → Promotion gates** edits each step's seven values: trades 1–1000
(whole), Sharpe 0–10, drawdown 1–100 %, win rate, PSR and DSR 0–1, profit
factor 1–10. **Reset to defaults** returns a step to the table above.
promotion-svc stores them (`strategies.promotion_gate_settings`) and reads
them on every advance, so a change applies to the next one; strategies
already approved are not re-checked. Net PnL and expectancy are not
editable.

## 4. Approve, or skip the gates

At `backtested` the button reads **Approve for paper trading** and asks for
a note. The approval checks the second step's gates on one more unused run
and records who approved and why. The gateway audits every advance and
approval (`audit.admin.strategy_advanced` / `strategy_approved`).

**Trade on paper without the gates** is there from `proposed`, `backtested`
or an older stage. It asks once, takes an optional note, and moves the
strategy straight to `approved` with no run and no gate. promotion-svc
records it as such (an artifact of type `gates_skipped`, with the operator
and the note), the registry notes it, the gateway audits it
(`strategy_gates_skipped`), and the list and the panel mark the strategy
**Gates skipped**. Everything after is as for any approved strategy: its
parameters lock, and every order goes through the risk gate.

## 5. Watch it trade

From the moment it is approved, `strategy-runner-svc` (`:8022`) runs the
strategy on paper. On every closed bar of the strategy's interval it:

1. closes the position if the bar reached the stop or target set at entry;
2. otherwise runs the family's evaluator on the same features as the
   backtest (`platform_strategies.features.compute_features`);
3. opens a position only when the strategy is flat (one at a time, as in the
   backtest), sized at its maximum allocation of paper equity at the bar's
   close; closes on a close signal;
4. sends the intent to the risk gate (`POST /api/v1/risk/evaluate`). Only an
   approved intent reaches paper-execution, which fills it with fees and
   slippage.

Each bar is decided once, and the decision is stored before anything is sent.
The strategy's panel on **Strategies** lists the latest decisions with the
risk verdict. Fills and positions show on **Portfolio** and **Positions**.
The protective watchdog in portfolio-state, when enabled
(`PORTFOLIO_WATCHDOG_ENABLED=true`; off by default), can also close a
position.

## 6. Stop

Press **Retire** in the strategy's panel and type its id to confirm. Retiring
is permanent and audited (`audit.admin.strategy_retired`); the panel then
shows the stage as `retired` with nothing next. On the next closed bar the
runner closes the strategy's open position, through the risk gate like any
other intent, and decides nothing for it after that.

**Pause** in an approved strategy's row on **Strategies**, or in its panel (it sets `is_active=false` in
the registry) stops its entries but keeps its exits: the runner still closes
the position on the stop and target set at entry, and on the evaluator's close
signal. **Resume** lets it enter again from the next closed bar. To stop all
trading at once, use the kill switch on **Settings**: the risk gate then
rejects every intent, exits included.

### Close a position by hand

**Close** on the position's row, under **Portfolio → Open positions** or on the paper monitor. The runner prices it at the
symbol's newest closed 1-minute bar and sends a close for the whole quantity
through the risk gate, like any exit; a close is refused when that bar is
stale, and a double click closes once (the intent id is fixed by strategy,
symbol and bar). An active strategy may open again on its next signal, so
**Also pause the strategy** is ticked by default; the pause is applied only
when the gate approved the close. The close is audited
(`audit.admin.position_closed_manually`) and listed with the runner's decisions.

### Start the paper account over

**Paper monitor → Reset paper account**, then type `reset`. One audited call
(`POST /api/v1/admin/reset-paper`) pauses every approved, active strategy (the
dialog lists them, so you can resume them), clears paper positions and orders,
puts the balance back at 100,000, resets the risk engine's book at that
equity (peak, drawdown, daily loss, exposures) and clears the runner's tracked
positions. The kill switch, maintenance mode and disabled symbols are kept: a
reset never lifts a stop. If a step fails the dialog names it; the risk book
is reset only when the portfolio reports its new equity.

## When something does not happen

| What you see | Where to look | Usual cause |
|---|---|---|
| Advance refused, "Failed gates: …" | the panel's message | the run is too short or too few trades; the family needs another run for DSR |
| No run offered in the panel | the backtest page | no completed run with the strategy's own parameters that is still unused |
| Approved, but no decision in the panel | `GET :8022/api/v1/runner/status` → `skipped` | no closed bar yet on a slow interval; market-data stopped (stale bars are not traded); a family or exit method the runner refuses |
| Decision `open`, verdict `rejected` | the decision's detail | a risk limit (position size, drawdown, exposure, kill switch); "equity not yet known" for the first poll after risk-engine starts |
| Decision with verdict `error` | the runner's log | the risk gate could not be reached; that bar is not retried |
| A position the runner does not manage | `strategy_runner.barriers` | it was not opened by the runner; the runner only tracks positions it opened |

The runner refuses what it cannot run exactly as the backtest did:
`pairs_trading` (two legs) and a `triple_barrier` exit. Such a strategy can be
promoted but is skipped by the runner, with the reason in `skipped`.

See also: [writing a new strategy family](./new-strategy-family.md) and the
[architecture](../architecture/README.md#strategy-lifecycle).
