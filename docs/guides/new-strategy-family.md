# Writing a new strategy family

A *family* is trading logic; a *strategy* is one family with fixed parameters,
a symbol and an interval. New parameters for an existing family need no code:
create another strategy from the dashboard. New logic needs a family, which is
three small pieces of Python. Once they exist, everything else picks the family
up on its own: the dashboard's New strategy form, the gateway's checks, the
backtest engine, the promotion gates and the paper runner.

| Piece | File | What it is |
|---|---|---|
| evaluator | `libs/platform-strategies/src/platform_strategies/evaluators.py` | the logic: features of one bar in, a signal or nothing out |
| registration | same file, `EVALUATOR_REGISTRY` | family name → evaluator class |
| template | `libs/platform-strategies/src/platform_strategies/families.py`, `FAMILY_TEMPLATES` | the parameters a user may set, with bounds, step and default |
| registry name | `apps/strategy-registry-svc/src/strategy_registry_svc/schemas.py`, `VALID_FAMILIES` | the registry refuses a family it does not know |

Before writing a family, check whether the `rules` family already covers the
idea: it combines the indicators in `platform_strategies.rules` (moving
averages, RSI, ATR, Bollinger bands, MACD, volume ratio, returns, highs and
lows) with `all`/`any` groups, a stop and a target, and needs no code. The
dashboard drafts one from a description (**Describe a strategy**). Write a
family when the logic needs state, another symbol, or a calculation outside
that list.

## 1. The evaluator

An evaluator is a class with one method:

```python
def evaluate(self, features: dict[str, float], strategy_params: dict[str, Any]) -> StrategySignal | None
```

The backtest engine and the paper runner both call it once per closed bar,
with the same inputs:

- `features` comes from `platform_strategies.features.compute_features` over
  the bars up to and including the current one: `close`, `sma_20`, `sma_50`,
  `ema_12`, `rsi_14`, `atr_14`, `bb_upper`, `bb_lower`, `bb_pct_b`, `macd`,
  `macd_signal`, `macd_histogram`, `volume_ratio`. A feature whose window is
  not full yet is missing from the dict, not zero.
- `strategy_params` holds the strategy's parameters plus `strategy_id`,
  `strategy_version`, `symbol` and `_close_history` (every close so far,
  oldest first) for logic that needs more than the features.

It returns `None` for "nothing to do", or a `StrategySignal`:

| `direction` | meaning | needs |
|---|---|---|
| `long` / `short` | open a position, if the strategy is flat | `entry_price`, and `stop_loss` / `take_profit` if you want them |
| `close_long` / `close_short` | close the matching position | nothing else |

The stop and target are prices. The backtest checks them against each later
bar's low and high; the paper runner stores them when the entry fills and
does the same. An entry while a position is open is ignored (one position
per strategy), so the evaluator does not need to know whether it is holding.

Rules that keep backtest and paper honest:

- **Deterministic and pure.** No I/O, no clock, no randomness, no state kept
  between calls. The same bar gives the same answer in a backtest and on
  paper.
- **Only the past.** Read only `features` and `_close_history`; both end at
  the current bar.
- **`None` while warming up.** Return `None` when a feature you need is
  missing.
- **Read every parameter by its quoted name**, for example
  `strategy_params.get("rsi_floor", 30.0)`. A test fails if the template
  offers a knob the evaluator never reads.

A complete example: buy a dip in an uptrend, close when it recovers.

```python
class RsiReversalEvaluator:
    """Long when RSI(14) dips below a floor while price holds above SMA50; close when RSI recovers.

    Parameters (via strategy_params):
        rsi_floor: float = 30.0 -- RSI below this is a dip worth buying
        rsi_exit: float = 55.0 -- RSI above this closes the long
        atr_multiplier: float = 1.5 -- stop distance in ATR(14)
        reward_risk_ratio: float = 2.0 -- target distance over stop distance
    """

    def evaluate(self, features: dict[str, float], strategy_params: dict[str, Any]) -> StrategySignal | None:
        rsi, sma_50 = features.get("rsi_14"), features.get("sma_50")
        close, atr = features.get("close"), features.get("atr_14")
        if rsi is None or sma_50 is None or close is None or atr is None:
            return None  # still warming up

        common = {
            "strategy_id": strategy_params.get("strategy_id", ""),
            "strategy_version": strategy_params.get("strategy_version", "1.0.0"),
            "symbol": strategy_params.get("symbol", ""),
        }
        if rsi > float(strategy_params.get("rsi_exit", 55.0)):
            return StrategySignal(
                **common,
                direction="close_long",
                confidence=0.6,
                entry_price=None,
                stop_loss=None,
                take_profit=None,
                rationale=f"RSI recovered to {rsi:.1f}",
            )
        if rsi >= float(strategy_params.get("rsi_floor", 30.0)) or close <= sma_50:
            return None

        entry = Decimal(str(close))
        stop_distance = Decimal(str(atr * float(strategy_params.get("atr_multiplier", 1.5))))
        reward = Decimal(str(strategy_params.get("reward_risk_ratio", 2.0)))
        return StrategySignal(
            **common,
            direction="long",
            confidence=0.6,
            entry_price=entry,
            stop_loss=entry - stop_distance,
            take_profit=entry + stop_distance * reward,
            rationale=f"RSI dip to {rsi:.1f} above SMA50 {sma_50:.2f}",
        )
```

The `rationale` is what the runner's decisions show on the dashboard; make
it say why.

## 2. Register it

```python
EVALUATOR_REGISTRY: dict[str, type] = {
    ...,
    "rsi_reversal": RsiReversalEvaluator,
}
```

and add `"rsi_reversal"` to `VALID_FAMILIES` in the registry's `schemas.py`.

## 3. The template

```python
FamilyTemplate(
    family="rsi_reversal",
    label="RSI reversal",
    description="Buys an RSI dip while price holds above its 50-bar average; closes on recovery.",
    parameters=(
        ParameterSpec("rsi_floor", 15.0, 40.0, 1.0, 30.0, "RSI below this opens a long", integer=False),
        ParameterSpec("rsi_exit", 45.0, 70.0, 1.0, 55.0, "RSI above this closes it"),
        _ATR_STOP,
        _REWARD_RISK,
    ),
    regimes=("trending_up",),
)
```

Bounds are a promise: the gateway refuses values outside them, and the
registry fixes the values once the strategy leaves `proposed`. Keep them to
what makes sense for the logic; textbook defaults are a fine start.
`regimes` must be names the registry accepts; copy them from a family with a
similar idea.

## 4. Test it

In `libs/platform-strategies/tests/`:

- the evaluator returns `long` on bars built to meet its conditions, `None`
  while warming up, and `close_long` when its exit is met (build bars, run
  `compute_features` on them, call `evaluate`);
- `test_families.py` already checks every template: an evaluator exists, it
  reads every parameter, defaults sit inside their bounds.

```bash
uv run pytest libs/platform-strategies apps/strategy-runner-svc
```

Then restart the services that import strategy code: `strategy-registry-svc`,
`api-gateway`, `backtest-engine-svc` and `strategy-runner-svc` (or the whole
stack). The family now appears under **Strategies → New strategy**; follow the
[end-to-end guide](./strategy-end-to-end.md) from there.

## A feature the list does not have

Add it to `compute_features` (`platform_strategies/features.py`) using the
helpers in `indicators.py`, and test it in `tests/test_features.py`. Both the
backtest and the runner get it, which is the point: never compute an input
inside an evaluator from something the other side would not have. The runner
reads 500 bars per decision (`FEATURE_WINDOW_BARS`); an indicator that needs
a longer window should read a `lookback_bars` parameter, which the runner
honours up to 1500 bars.

## What the runner will not run

The paper runner refuses what it cannot run exactly as the backtest does, and
lists the reason in its status instead of approximating:

- **More than one leg** (`pairs_trading`): an evaluator sees one symbol.
- **An exit method other than fixed stops and targets** (`exit_method:
  triple_barrier`): the backtest's barrier simulation has no paper
  counterpart yet.

Such a family can still be backtested and promoted; it just does not trade
on paper. `tsmom` is a reminder of the cost: its backtest uses a dedicated
simulator while the runner uses its evaluator, so its runner logic mirrors
the simulator's (exit on a signal flip) by hand. A new family that keeps to
the evaluator avoids that.
