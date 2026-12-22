# Natural-language strategies, paper account controls and small fixes — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a user describe a strategy in words, review the LLM's rule-set draft and add it; give the paper sandbox pause/resume, a full reset and manual position close; fix the seed and candle gaps.

**Architecture:** A new `rules` family in `platform-strategies` (schema, validator, describer, evaluator) runs identically in backtest-engine and strategy-runner. llm-research-svc drafts rule sets with the Settings-sourced backend registry and writes nothing; the dashboard creates the strategy through the existing gateway create route only on the user's confirmation. Account controls extend the gateway's admin reset, add a risk-engine book reset, and add runner routes for clearing barriers and closing a position through the risk gate.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy async, Alembic, pydantic v2, pytest; React + TypeScript + vitest dashboard.

**Spec:** `docs/superpowers/specs/2026-12-22-natural-language-strategies-design.md`

## Global Constraints

- Paper only: `environment` is `"paper"` everywhere; no live path is added.
- TDD: each test is run RED before its code is written.
- No model-written code is executed; the LLM produces data in the rules schema only.
- A draft is never saved without the user pressing **Add strategy**.
- Rules are fixed after `proposed`, like every family.
- Every new UI string exists in `en` and `tr` (`make check-i18n`).
- Checks before each commit: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy .`, `uv run pytest -m "not integration" -q`, `make -s leak-scan check-i18n check-clock check-lookahead`; dashboard `npx tsc -b --noEmit`, `npm run -s lint`, `npx vitest run`.
- Architecture docs (`docs/architecture/system-design.svg`, `docs/architecture/README.md`, root `README.md`) and `docs/guides/strategy-end-to-end.md` change in the same commit as the part they describe.
- Live state changes (migration, restart, reset, backfill) only after asking the user; commit and push only on their approval. One commit per part.

## Review Focus

1. A reset while a strategy is mid-position: afterwards no barriers remain, the strategy is paused, and the risk engine's peak equity is 100,000 (not 107,996). — Task 4 test `test_reset_paper_pauses_resets_and_clears_in_order`.
2. Double-clicking **Close**: the second request publishes nothing. — Task 6 test `test_a_repeated_manual_close_publishes_once`.
3. Closing when the symbol's newest 1m bar is stale or missing: refused with a message, nothing sent. — Task 6 test `test_a_manual_close_without_a_fresh_price_is_refused`.
4. An LLM reply that names an indicator outside the list, or a period of 1000: never returned as a draft. — Task 9 test `test_an_invalid_reply_is_retried_once_then_failed`.
5. A rule using `crosses_above` on the first bar of history (no previous bar): evaluates false, no crash. — Task 7 test `test_crosses_need_a_previous_bar`.

---

## Part 1 — small fixes (commit 1)

### Task 1: Idempotent example seed

**Files:**
- Modify: `apps/strategy-registry-svc/src/strategy_registry_svc/seed.py`
- Test: `tests/integration/strategy_registry_svc/test_seed_idempotent.py` (create; add `__init__.py`)

**Interfaces:**
- Produces: `async def insert_missing(session: AsyncSession, rows: list[dict[str, Any]]) -> int` — inserts rows whose `strategy_id` is absent, returns how many were inserted. `seed()` calls it and logs `seed_complete added=<n> skipped=<m>`.

- [ ] **Step 1: Write the failing test** `test_seeding_twice_adds_nothing_the_second_time`: build two rows with ids `itest-seed-<uuid8>-a/-b` (reuse `_example(...)` shape), call `insert_missing` twice in separate sessions; assert first returns 2, second returns 0; clean up the rows.
- [ ] **Step 2: Run RED** — `uv run pytest tests/integration/strategy_registry_svc/test_seed_idempotent.py -m integration -q` with `PLATFORM_DATABASE_URL` exported from `.env` in a subshell. Expected: ImportError on `insert_missing`.
- [ ] **Step 3: Implement** with `sqlalchemy.dialects.postgresql.insert(Strategy).values(row).on_conflict_do_nothing(index_elements=["strategy_id"]).returning(Strategy.strategy_id)`.
- [ ] **Step 4: Run GREEN** — same command. Expected: 1 passed.

### Task 2: Fill the stored candle gaps (operation, no code)

- [ ] **Step 1:** List gaps for BTC-USDT, ETH-USDT, SOL-USDT 1h with the window query (`lag(open_time)` over `market_data.candles`, gaps > 1 h).
- [ ] **Step 2:** Dry-run `POST /api/v1/ops/candles/backfill` for each gap range; show the plan to the user.
- [ ] **Step 3:** On approval, run the jobs; poll `GET /api/v1/ops/candles/backfill/{job_id}` until done; re-run the gap query. Expected: no gaps > 1 h inside each symbol's stored range. If backfill is disabled by settings, stop and report instead.
- [ ] **Step 4: Commit part 1** (Task 1 code + the plan; the design is already committed): `fix(registry): example seed adds only what is missing`.

---

## Part 2 — pause, resume and reset (commit 2)

### Task 3: Risk-engine book reset

**Files:**
- Modify: `apps/risk-engine-svc/src/risk_engine_svc/state.py`, `apps/risk-engine-svc/src/risk_engine_svc/routes.py`
- Test: `apps/risk-engine-svc/tests/test_reset_book.py`

**Interfaces:**
- Produces: `RiskStateManager.reset_book(environment: str, equity: float) -> None` — sets `peak_equity=equity`, `current_drawdown_pct=0`, `daily_pnl=0`, `daily_loss_count=0`, `open_position_count=0`, `gross_exposure=0`, `net_exposure=0`; keeps `kill_switch_*`, `maintenance_mode`, `disabled_symbols`, the multiplier; refreshes the Redis cache.
- Produces: `POST /api/v1/risk/state/reset` body `{"environment": "paper", "equity": <float > 0>}` → `{"status": "reset", "environment": "paper", "peak_equity": <equity>}`; guarded by `override_guard`; publishes an audit event `risk.state_reset` with the actor.

- [ ] **Step 1: Write failing tests:** `test_reset_book_zeroes_the_book_and_keeps_the_stops` (state with peak 107,996, dd 7.4, daily_pnl −50, kill switch on, maintenance on, disabled `["SOL-USDT"]`; after `reset_book("paper", 100_000)` peak is 100,000, dd 0, pnl 0, and the three stops unchanged); `test_reset_route_refuses_a_non_positive_equity` (422).
- [ ] **Step 2: Run RED** — `uv run pytest apps/risk-engine-svc/tests/test_reset_book.py -q`.
- [ ] **Step 3: Implement** following `refresh_drawdown` (session, `_default_state` when missing, `_cache_state`).
- [ ] **Step 4: Run GREEN.**

### Task 4: Runner barrier clear and gateway reset orchestration

**Files:**
- Modify: `apps/strategy-runner-svc/src/strategy_runner_svc/store.py`, `.../main.py`, `.../config.py`
- Modify: `apps/api-gateway/src/api_gateway/routes/admin.py`
- Test: `apps/strategy-runner-svc/tests/test_app.py`, `tests/unit/services/test_api_gateway_reset_paper.py` (create)

**Interfaces:**
- Produces: `RunnerStore.clear_barriers() -> int` (both stores); runner `POST /api/v1/runner/barriers/clear` → `{"cleared": n}`, guarded by `require_scopes(Permission.OVERRIDE_RISK)` the way paper-execution guards `/reset` (auth on unless `STRATEGY_RUNNER_AUTH_REQUIRED=false` in tests).
- Produces: gateway `POST /admin/reset-paper` now runs, in order: (1) list approved strategies from the registry (`stage=approved`, paged) and PATCH `is_active=false` for the active ones; (2) paper-execution and portfolio resets (existing, in parallel); (3) `POST {risk}/api/v1/risk/state/reset` with `equity` = the portfolio reset's `initial_equity`; (4) `POST {runner}/api/v1/runner/barriers/clear`. Response `details`: `paused_strategies: list[str]`, and one result per step; any failed step → `status="partial_failure"`. Steps 3–4 run even if 1 failed; step 3 needs step 2's equity (default 100000 when portfolio failed is **not** allowed: skip 3 and mark it failed).

- [ ] **Step 1: Write failing tests:** runner `test_clear_barriers_route_reports_how_many` (two barriers set → `{"cleared": 2}`, store empty after); gateway `test_reset_paper_pauses_resets_and_clears_in_order` (respx mocks; assert call order registry-list → PATCH × active approved only → paper+portfolio → risk reset with equity 100000 → runner clear; `paused_strategies` lists exactly the active approved ids); `test_reset_paper_reports_a_failed_step` (risk reset 500 → `partial_failure`, runner clear still called).
- [ ] **Step 2: Run RED.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run GREEN.**

### Task 5: Dashboard pause/resume and reset

**Files:**
- Modify: `apps/dashboard/src/api/client.ts`, `apps/dashboard/src/hooks/useStrategies.ts`, `apps/dashboard/src/components/strategies/PromotionPanel.tsx`, `apps/dashboard/src/pages/PortfolioPage.tsx`, locales `en`/`tr`
- Create: `apps/dashboard/src/components/strategies/PauseStrategy.tsx`, `apps/dashboard/src/components/portfolio/ResetPaperAccount.tsx` (+ tests)

**Interfaces:**
- Produces: `api.pauseStrategy(id)`, `api.resumeStrategy(id)`, `api.resetPaper(): Promise<AdminActionResponse>`; hooks `usePauseStrategy`, `useResumeStrategy`, `useResetPaper` invalidating the strategies, promotion, runner, positions and portfolio queries.
- PauseStrategy: shown when `stage === 'approved'`; label Pause when `is_active`, Resume otherwise; Pause dialog text says exits keep running.
- ResetPaperAccount: danger `ConfirmDialog` with `requireTypedConfirmation="reset"`; after success shows the paused strategy ids and any failed step.

- [ ] **Step 1: Write failing tests:** `PauseStrategy` shows Pause for an active approved strategy and calls `pauseStrategy` on confirm; shows Resume when inactive; `ResetPaperAccount` keeps confirm disabled until `reset` is typed, then calls `resetPaper` and lists `paused_strategies`.
- [ ] **Step 2: Run RED** — `npx vitest run src/components/strategies/PauseStrategy.test.tsx src/components/portfolio/ResetPaperAccount.test.tsx`.
- [ ] **Step 3: Implement**, reusing `RetireStrategy.tsx`'s structure.
- [ ] **Step 4: Run GREEN**, then the full dashboard checks.
- [ ] **Step 5: Live check** (after asking): restart risk-engine, runner, gateway; reset from the UI; verify equity 100,000, risk `peak_equity` 100,000, `strategy_runner.barriers` empty, strategies paused as listed.
- [ ] **Step 6: Docs + commit part 2:** guide (pause, resume, reset section), architecture README admin row, root README highlight. `feat(paper): pause, resume and a full paper reset from the dashboard`.

---

## Part 3 — close a position by hand (commit 3)

### Task 6: Runner manual close

**Files:**
- Create: `infrastructure/alembic/migrations/versions/0006_runner_manual_closes.py`, `apps/strategy-runner-svc/src/strategy_runner_svc/manual.py`
- Modify: `.../store.py`, `.../main.py`, `.../clients.py`
- Test: `apps/strategy-runner-svc/tests/test_manual.py`, `tests/integration/strategy_runner_svc/test_postgres_runner_store.py`

**Interfaces:**
- Migration 0006: table `strategy_runner.manual_closes` (`intent_id` text PK, `strategy_id`, `symbol`, `bar_open_time` timestamptz, `direction` check in (`close_long`,`close_short`), `quantity` numeric, `actor`, `verdict`, `detail`, `created_at`).
- Produces: `RunnerStore.claim_manual(record: ManualClose) -> bool`, `finish_manual(intent_id, verdict, detail) -> None`, `recent_manual(strategy_id: str | None, limit: int) -> list[ManualClose]`.
- Produces: `async def close_position(deps: RunnerDeps, *, strategy_id: str, symbol: str, actor: str) -> ManualCloseResult` in `manual.py` (`ManualCloseResult(verdict: str, detail: str | None, intent_id: str | None)`): position via `deps.position_of`; price = newest closed 1m bar of `symbol` (`deps.closed_bars(symbol, "1m", 2)`), refused when older than 2 minutes; intent id `uuid5(_NS, f"manual|{strategy_id}|{symbol}|{bar_open_time.isoformat()}")`; claim first; risk request for the whole quantity; publish only when approved; on approval `set_barriers(strategy_id, None)`.
- Produces: runner `POST /api/v1/runner/close` body `{strategy_id, symbol, actor}` (guarded like Task 4), 404 when no position, 409 when already claimed; `GET /api/v1/runner/decisions` adds `manual_closes` (recent, same filter).

- [ ] **Step 1: Write failing tests:** `test_a_manual_close_sells_the_whole_long_through_the_gate` (position long 0.25 → request `close_long` 0.25, published, barriers dropped); `test_a_repeated_manual_close_publishes_once`; `test_a_manual_close_without_a_fresh_price_is_refused`; `test_a_rejected_manual_close_publishes_nothing`; integration `test_manual_close_claim_is_idempotent`.
- [ ] **Step 2: Run RED.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run GREEN.**

### Task 6b: Gateway and dashboard close

**Files:**
- Modify: `apps/api-gateway/src/api_gateway/routes/strategies.py` (or a new `positions.py` registered beside it), `apps/dashboard/src/api/client.ts`, the positions table in `apps/dashboard/src/pages/PortfolioPage.tsx`, locales
- Create: `apps/dashboard/src/components/portfolio/ClosePosition.tsx` (+ test)
- Test: `tests/unit/services/test_api_gateway_close_position.py`

**Interfaces:**
- Gateway `POST /api/v1/positions/close` `{strategy_id, symbol, pause_strategy: bool = true}` → runner close (actor = operator), then, if `pause_strategy` and the close was approved, `PATCH is_active=false` on the registry; audit `position_closed_manually`.
- ClosePosition: button per open paper position; dialog with the "close and pause the strategy" checkbox (default on) and the re-entry warning.

- [ ] **Step 1: Write failing tests:** gateway forwards and pauses only when approved and requested; dashboard dialog sends `pause_strategy` per the checkbox.
- [ ] **Step 2: Run RED.**  **Step 3: Implement.**  **Step 4: Run GREEN.**
- [ ] **Step 5: Live check** (after asking: migrate 0006, restart runner + gateway): open a position with a test strategy as on 2026-12-22, close it from the UI, verify flat position, manual-close row, strategy paused; retire the test strategy.
- [ ] **Step 6: Docs + commit part 3.** `feat(paper): close a position by hand through the risk gate`.

---

## Part 4 — natural-language strategies (commit 4)

### Task 7: The `rules` schema, validator, describer and evaluator

**Files:**
- Create: `libs/platform-strategies/src/platform_strategies/rules.py`
- Modify: `libs/platform-strategies/src/platform_strategies/evaluators.py` (register), `.../families.py` (template entry with no slider parameters, flagged `described=True`)
- Test: `libs/platform-strategies/tests/test_rules.py`

**Interfaces:**
- Produces (exact names): `RuleSet` (pydantic, `extra="forbid"`, the schema of the spec's Part 4); `validate_rules(params: dict[str, Any]) -> list[str]`; `describe(rules: RuleSet, language: Literal["en","tr"]) -> list[str]`; `max_lookback(rules: RuleSet) -> int`; `HISTORY_KEY = "_bars"` — the key under which callers pass `{"open": [...], "high": [...], "low": [...], "close": [...], "volume": [...]}` (oldest first, decision bar last); `RulesEvaluator.evaluate(features, strategy_params) -> StrategySignal | None` (long/short entry with stop and target from the spec's kinds, `close_long`/`close_short` from exit groups, `None` otherwise; entry beats nothing when both sides fire → `None`).
- Limits pinned by the spec: integer args 2–500; std 0.5–4; 1–6 conditions per group; stop `pct` 0.002–0.5, `atr` 0.5–10; target also `r` 0.5–10.

- [ ] **Step 1: Write failing tests:** `test_a_valid_rule_set_has_no_problems`; `test_unknown_indicator_and_out_of_range_period_are_reported` (two problems, `field: reason` form); `test_describe_reads_like_the_dashboard_lines` (en: `"Long when RSI(14) < 25 and close > SMA(200)"`, tr equivalent); `test_max_lookback_is_the_longest_window`; `test_rsi_rule_fires_on_the_bar_it_crosses`; `test_crosses_need_a_previous_bar`; `test_both_sides_firing_is_no_signal`; `test_the_evaluator_uses_no_bar_after_the_decision_bar` (appending a future bar to a copy changes nothing for the earlier decision).
- [ ] **Step 2: Run RED** — `uv run pytest libs/platform-strategies/tests/test_rules.py -q`.
- [ ] **Step 3: Implement** indicators with `platform_strategies.indicators` where they exist; `highest`/`lowest` over bars before the decision bar.
- [ ] **Step 4: Run GREEN**, plus `make -s check-lookahead`.

### Task 8: Backtest and runner run `rules` the same way

**Files:**
- Modify: `apps/backtest-engine-svc/src/backtest_engine_svc/runner.py` (pass `HISTORY_KEY` window for `rules`; warmup `max_lookback + 2`), `apps/strategy-runner-svc/src/strategy_runner_svc/decision.py` (pass the same window), `.../tick.py` (`_bars_needed` for `rules`), `apps/strategy-registry-svc/src/strategy_registry_svc/schemas.py` (`VALID_FAMILIES` + `rules`), `apps/api-gateway/src/api_gateway/routes/strategies.py` (`_registry_body`: `rules` validated by `validate_rules`; `description` required for `rules`; `created_by` from a new optional request field `drafted_by` → `llm-draft:<backend>/<model>`)
- Test: `tests/correctness/test_rules_parity.py`, `apps/strategy-runner-svc/tests/test_decision.py`, `tests/unit/services/test_api_gateway_strategy_create.py`

**Interfaces:**
- Consumes: Task 7's `RulesEvaluator`, `HISTORY_KEY`, `max_lookback`, `validate_rules`.
- Produces: `NewStrategyRequest.drafted_by: str | None` (pattern `^[a-z0-9._:/-]{1,120}$`).

- [ ] **Step 1: Write failing tests:** `test_backtest_and_runner_signal_alike_bar_for_bar` (one rule set, 400 synthetic candles; backtest per-bar signals vs runner `decide()` over each prefix); gateway `test_a_rules_strategy_is_validated_by_its_own_checker` (bad rules → 422 with problems; good → registry body has `family="rules"`, `created_by="llm-draft:claude-cli/sonnet"` when `drafted_by` given).
- [ ] **Step 2: Run RED.**  **Step 3: Implement.**  **Step 4: Run GREEN.**

### Task 9: Drafting in llm-research-svc

**Files:**
- Create: `apps/llm-research-svc/src/llm_research_svc/strategy_draft/{__init__.py,analyzer.py,api.py,wiring.py,models.py,prompts.py}`
- Modify: `apps/llm-research-svc/src/llm_research_svc/main.py` (init + include router), gateway `apps/api-gateway/src/api_gateway/routes/strategies.py` (`POST /api/v1/strategies/draft` proxy, timeout 120 s)
- Test: `apps/llm-research-svc/tests/test_strategy_draft.py`, `tests/unit/services/test_api_gateway_strategy_draft.py`

**Interfaces:**
- Consumes: `LLMClient.structured_call`, the registry resolve pattern in `market_analysis/wiring.py`, Task 7's `RuleSet`, `validate_rules`, `describe`.
- Produces: `POST /strategy-draft` request `DraftRequest(text: str 10–2000, language: Literal["en","tr"], symbol: str | None, interval: str | None, backend: str | None)`; response `DraftResponse(ok: bool, draft: dict | None, lines: list[str], assumptions: list[str], unsupported: list[str], problems: list[str], backend: str, model: str, cost_usd: float)`; `draft` holds `name`, `symbol`, `interval`, `parameters` (the rule set).
- `StrategyDrafter.draft(request) -> DraftResponse`: one call; if `validate_rules` reports problems, one retry with the problems appended to the user message; still invalid → `ok=False` with `problems`.

- [ ] **Step 1: Write failing tests** with `MockLLMClient`: `test_a_valid_reply_becomes_a_draft_with_readable_lines`; `test_an_invalid_reply_is_retried_once_then_failed` (two invalid replies → `ok=False`, two calls, problems listed); `test_a_corrected_retry_is_accepted`; `test_the_system_prompt_lists_every_indicator` (each name from `RuleSet` indicator literal appears); `test_the_system_prompt_sets_the_one_minute_floor` (the prompt says the shortest window is one closed 1m candle, that decisions come about 20–25 s after the candle closes, and that any shorter window or tick-level condition goes to `unsupported`, never silently rounded); gateway proxy passes body and maps 504 on timeout.
- [ ] **Step 2: Run RED.**  **Step 3: Implement.**  **Step 4: Run GREEN.**

### Task 10: Dashboard "Describe a strategy"

**Files:**
- Create: `apps/dashboard/src/components/strategies/DescribeStrategy.tsx`, `.../DraftCard.tsx` (+ tests)
- Modify: `apps/dashboard/src/api/client.ts` (`draftStrategy`, `createStrategy` gains `drafted_by`), `apps/dashboard/src/pages/StrategiesPage.tsx`, the strategy row/panel marker, locales

**Interfaces:**
- Consumes: gateway `POST /api/v1/strategies/draft` and the existing create route.
- DraftCard shows `lines`, `assumptions`, `unsupported` (highlighted), "drafted by `<backend>/<model>`", a strategy-id field (suggested slug of `name` + `-v1`, same pattern as the create form), allocation (default 10), **Add strategy** / **Discard**. Add sends `family: "rules"`, `parameters: draft.parameters`, `description: <the user's text>`, `drafted_by: "llm-draft:<backend>/<model>"`.
- Marker: rows/panels with `created_by` starting `llm-draft:` show "Drafted by <model> from a description".

- [ ] **Step 1: Write failing tests:** describing calls `draftStrategy` and renders the card; Discard creates nothing; Add calls `createStrategy` with exactly the fields above; a failed draft shows `problems` and no Add button; the marker renders for `llm-draft:` rows.
- [ ] **Step 2: Run RED.**  **Step 3: Implement.**  **Step 4: Run GREEN** + full dashboard checks.

### Task 11: Live check, docs, commit part 4

- [ ] **Step 1:** Restart registry, gateway, backtest-engine, runner, llm-research (after asking).
- [ ] **Step 2:** Draft "RSI 14'ün 30'un altına inip fiyatın 50 günlük ortalamanın üstünde olduğu yerde al, RSI 60'ı geçince sat, %3 zarar durdur" on BTC-USDT 1h; check lines, add, run a backtest from the panel; confirm trades and the promotion panel's evidence.
- [ ] **Step 3:** Docs: guide section "Describe a strategy", `new-strategy-family.md` note that `rules` exists, architecture README + SVG (llm-research → gateway draft edge), root README highlight. Regenerate SVG with the scratchpad generator and render-check.
- [ ] **Step 4:** All checks; commit `feat(strategies): describe a strategy in words, review the rule-set draft and add it`.
