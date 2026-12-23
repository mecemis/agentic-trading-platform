# Shorter promotion path, editable gates, and trading without the gates

Approved by the user on 2026-12-23.

## Intent

The path from a new strategy to paper trading had five gated clicks, and the
last one asked for production-grade numbers (50 trades, Sharpe 1.0, PSR 0.95,
DSR 0.90) that a paper strategy rarely meets. People should get from an idea
to paper trading in two steps, choose how strict those steps are, and, if
they want, start a strategy on paper with no gates at all. A refusal should
read as a list of what failed, not as a raw API error.

Paper only throughout: none of this touches live trading.

## Decisions

- **Path.** `proposed → backtested → approved`. Two runs, each not used
  before: one to test, one on another window to approve. The intermediate
  stages (`walk_forward`, `wf_validated`, `sandbox`, `sb_validated`, `shadow`,
  `sh_validated`) stay in the enum for history; a strategy at any of them
  moves next to `approved`, so nobody is stranded.
- **Default gates.** `backtested`: the research tier as today (30 trades,
  Sharpe 0.5, drawdown ≤ 25 %, win rate 0.30, profit factor 1.0, PSR 0.60,
  DSR 0.50). `approved`: the forward tier (30 trades, Sharpe 0.75,
  drawdown ≤ 20 %, win rate 0.35, profit factor 1.1, PSR 0.80, DSR 0.70).
- **Editable gates.** Settings → Promotion gates edits both steps: minimum
  trades, Sharpe, maximum drawdown %, win rate, profit factor, PSR, DSR.
  Save and Reset to defaults. Stored in Postgres, read on every advance,
  audited on change, validated on the server.
  - Not editable: net PnL ≥ 0 and expectancy ≥ 0, so no setting lets a
    losing strategy through; profit factor cannot go below 1.0 for the same
    reason. *(Assistant's call, stated to the user.)*
  - Both steps are editable, not only approval: same mechanism, and the
    first step was where the user met the refusal. *(Assistant's call.)*
- **Trade without the gates.** A second button on the promotion panel, for a
  strategy at `proposed`, `backtested` or a legacy stage: a confirmation
  ("this strategy starts trading on paper without passing any gate") and an
  optional note. The strategy goes straight to `approved` and the runner
  picks it up on its next bar.
  - The promotion record and the audit log say the gates were skipped and
    by whom; the strategies list and the panel show a **Gates skipped**
    marker, so a strategy approved on evidence never looks like one that
    was not.
  - Unchanged: every order still passes the risk gate; pause, retire,
    manual close, reset and the kill switch work as before; parameters lock
    as for any approved strategy.
  - Rejected alternative: a "trial" flag that trades a `proposed` strategy.
    Its parameters would stay editable while it holds a position, and the
    runner would need a second rule for what it trades.
- **Readable refusal.** promotion-svc's 422 carries each failed gate with its
  threshold and actual value; the panel lists them in the user's language
  ("Minimum trades: 30 needed, 20 here").

## Left to the builder

Storage shape, endpoint paths, the exact bounds of each editable value.
