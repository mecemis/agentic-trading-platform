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
  `MARKET_DATA_BACKFILL_ENABLED=true` in `.env`, restart `market-data-svc`, and
  backfill from the backtest page's data check (public Binance data).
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

## 2. Backtest

**Backtest it** on the strategy's row opens the backtest page with the
strategy, symbol and interval picked. The data check under the form shows the
stored window; **Use this window** picks it. Run it.

A run that uses the strategy's own parameters is *evidence*. A run with a
research override (other parameter values) is not, but it still counts as a
variant the family has tried, which the deflated Sharpe gate needs (step 3).

## 3. Promote, one stage at a time

`proposed → backtested → wf_validated → sb_validated → sh_validated →
approved`. The registry also shows its running stages (`walk_forward`,
`sandbox`, `shadow`); promotion-svc records them as it passes through.

Click the strategy on **Strategies**. The panel shows the stage, the next
stage and the evidence so far. Pick a completed run and press **Advance**.
promotion-svc fetches that run's trades itself and runs the next stage's
gates. A refusal lists every gate that failed and nothing is stored.

What each run must be:

| Rule | Why |
|---|---|
| a completed run of this strategy, with its own parameters | the gates judge the definition that will trade |
| on a symbol and interval the strategy trades | evidence on another market says nothing about this one |
| not used for an earlier stage | each stage is "passed again on a new window" |

So backtest a later window for each stage. The **deflated Sharpe** gate
compares the run with the other runs of the same family (up to 30), so the
first strategy of a family needs at least one more run: another window, or a
research override.

Gate tiers (`evaluation_svc.metrics.GATE_TIERS`):

| Stages | trades | Sharpe | PSR | DSR | max drawdown | win rate | profit factor |
|---|---|---|---|---|---|---|---|
| research (`backtested`, `wf_validated`) | ≥ 30 | ≥ 0.5 | ≥ 0.60 | ≥ 0.50 | 25 % | 30 % | ≥ 1.0 |
| forward (`sb_validated`, `sh_validated`) | ≥ 30 | ≥ 0.75 | ≥ 0.80 | ≥ 0.70 | 20 % | 35 % | ≥ 1.1 |
| `approved` | ≥ 50 | ≥ 1.0 | ≥ 0.95 | ≥ 0.90 | 15 % | 40 % | ≥ 1.2 |

Every tier also asks for a non-negative net PnL and expectancy. They are generic starting points, not tuned values. Sandbox and shadow are
judged on backtests too; nothing trades forward before approval.

## 4. Approve

After `sh_validated` the button reads **Approve for paper trading** and asks
for a note. The approval runs the strictest gates on one more unused run and
records who approved and why. The gateway audits every advance and approval
(`audit.admin.strategy_advanced` / `strategy_approved`).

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

**Pause** in the panel of an approved strategy (it sets `is_active=false` in
the registry) stops its entries but keeps its exits: the runner still closes
the position on the stop and target set at entry, and on the evaluator's close
signal. **Resume** lets it enter again from the next closed bar. To stop all
trading at once, use the kill switch on **Settings**: the risk gate then
rejects every intent, exits included.

### Close a position by hand

**Paper monitor → Close** on the position's row. The runner prices it at the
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
