# Shorter Promotion Path Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Two-step promotion (`proposed → backtested → approved`) with gate thresholds editable from Settings, a "trade without the gates" path, and refusals the panel lists readably.

**Architecture:** evaluation-svc's gate check takes optional threshold overrides; promotion-svc stores them (new table, migration 0007), reads them on every advance, and gains a skip-gates call; the registry accepts the shorter transitions; the gateway proxies and audits; the dashboard adds a Settings card, a skip button with marker, and a gate-failure list.

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy async / Alembic; React + TanStack Query + i18next; pytest, vitest.

**Spec:** `docs/superpowers/specs/2026-12-23-shorter-promotion-design.md`

## Global Constraints

- Paper only; nothing reaches `live` from these paths (`next_stage` stays `None` at `approved`).
- Default gates: `backtested` = research tier (min_trades 30, min_sharpe 0.5, max_drawdown_pct 25, min_win_rate 0.30, min_profit_factor 1.0, min_psr 0.60, min_dsr 0.50); `approved` = forward tier (30, 0.75, 20, 0.35, 1.1, 0.80, 0.70).
- Editable keys and bounds: `min_trades` int 1–1000; `min_sharpe` 0–10; `max_drawdown_pct` 1–100; `min_win_rate` 0–1; `min_profit_factor` 1.0–10; `min_psr` 0–1; `min_dsr` 0–1. `min_net_pnl` and `min_expectancy` are fixed at 0.
- Editable stages: `backtested`, `approved` only.
- Legacy stages (`walk_forward`, `wf_validated`, `sandbox`, `sb_validated`, `shadow`, `sh_validated`) move next to `approved`.
- Skip-gates allowed from `proposed`, `backtested` and the legacy stages; recorded with `gates_skipped: true`, the operator and the note; audited.
- Every user-facing string in both `en` and `tr` locales; no Turkish literals outside locale catalogs.
- TDD: every test below is written and seen failing before its code.

## Review Focus

- A strategy already at a legacy stage (e.g. `wf_validated`) in both promotion-svc and the registry: its next advance must reach `approved` and the registry must accept the write.
- Saved thresholds outside bounds or with unknown keys: refused with 422, nothing stored.
- A skipped strategy that is later retired, or skip pressed twice: the second skip is a 409, not a second record.
- Settings saved for `approved` while a strategy waits at `backtested`: the next approve uses the saved values (read per advance, not cached at start).
- A refusal whose detail lacks the structured `gates` list (e.g. the evidence-problems 422): the panel still shows the text.

---

### Task 1: Gate thresholds take overrides; approval uses the forward tier

**Files:**
- Modify: `apps/evaluation-svc/src/evaluation_svc/metrics.py`
- Test: `apps/evaluation-svc/tests/unit/test_gate_overrides.py`

**Interfaces:**
- Produces: `EDITABLE_GATES: dict[str, tuple[type, float, float]]` (key → (int|float, min, max)); `EDITABLE_STAGES = ("backtested", "approved")`; `default_thresholds(stage: str) -> dict[str, Any]`; `check_promotion_gates(report, target_stage, thresholds: Mapping[str, Any] | None = None) -> list[GateResult]` — `thresholds` overlays only `EDITABLE_GATES` keys on the stage defaults.

- [ ] **Step 1: Write the failing tests**: `test_approval_defaults_to_the_forward_tier` (`default_thresholds("approved")["min_sharpe"] == 0.75`, `["min_trades"] == 30`, `["min_dsr"] == 0.70`); `test_overrides_replace_only_editable_keys` (override `{"min_trades": 5, "min_net_pnl": -1000}` on a 6-trade losing report: `min_trades` passes, `min_net_pnl` still fails); `test_no_overrides_keeps_the_defaults`.
- [ ] **Step 2: Run** `uv run pytest apps/evaluation-svc/tests/unit/test_gate_overrides.py -q` — Expected: FAIL (import error).
- [ ] **Step 3: Implement**: `GATE_TIERS["approved"] = _FORWARD_GATES`; add the constants and the parameter.
- [ ] **Step 4: Run** the file and the evaluation-svc suite — Expected: PASS (fix any test that pinned the old approved tier).
- [ ] **Step 5: Commit** `feat(evaluation): gate thresholds take editable overrides; approval uses the forward tier`.

### Task 2: The two-step path in promotion-svc and the registry

**Files:**
- Modify: `apps/promotion-svc/src/promotion_svc/candidates.py`, `apps/promotion-svc/src/promotion_svc/evidence.py`, `apps/strategy-registry-svc/src/strategy_registry_svc/service.py`
- Test: `apps/promotion-svc/tests/test_evidence.py`, `apps/promotion-svc/tests/test_gated_transitions.py`, registry service tests

**Interfaces:**
- Produces: `next_stage("backtested") == "approved"`; `next_stage(<legacy>) == "approved"`; `registry_steps(registry_stage, target) -> list[str]` returns `["approved"]` from `backtested`, a legacy stage or (for skip) `proposed`; registry `_LEGAL_TRANSITIONS: dict[str, frozenset[str]]` with `proposed → {backtested, approved}`, `backtested → {approved}`, each legacy → `{approved}`, `approved → {live}`.

- [ ] **Step 1: Write the failing tests**: `test_backtested_moves_next_to_approved`; `test_a_legacy_stage_moves_next_to_approved` (parametrized over the six); `test_registry_steps_from_backtested_is_approved_only`; `test_registry_steps_from_proposed_to_approved_is_one_write`; registry: `test_proposed_may_go_straight_to_approved`, `test_a_legacy_stage_may_go_to_approved`, `test_backtested_may_not_go_to_walk_forward`.
- [ ] **Step 2: Run** them — Expected: FAIL on the new transitions.
- [ ] **Step 3: Implement** the tables; `REGISTRY_ORDER` becomes `(proposed, backtested, approved, live)` with legacy stages ranked between `backtested` and `approved`.
- [ ] **Step 4: Run** promotion-svc, registry and `tests/unit/services/test_api_gateway_strategy_promotion.py` — Expected: PASS after updating tests that walked the old path.
- [ ] **Step 5: Commit** `feat(promotion): two steps to paper trading, legacy stages move next to approved`.

### Task 3: Stored gate settings, read on every advance; structured refusals

**Files:**
- Create: `infrastructure/alembic/migrations/versions/0007_promotion_gate_settings.py`, `apps/promotion-svc/src/promotion_svc/gate_settings.py`
- Modify: `apps/promotion-svc/src/promotion_svc/{routes,strategy_routes,main}.py`
- Test: `apps/promotion-svc/tests/test_gate_settings.py`, `apps/promotion-svc/tests/test_strategy_promotion.py`

**Interfaces:**
- Consumes: Task 1's `EDITABLE_GATES`, `EDITABLE_STAGES`, `default_thresholds`, `check_promotion_gates(..., thresholds=)`.
- Produces: table `strategies.promotion_gate_settings(stage text PK CHECK (stage IN ('backtested','approved')), thresholds jsonb NOT NULL, updated_by text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now())`; `GateSettingsStore` Protocol with `async get(stage) -> dict[str, Any]` (stored overrides, `{}` if none), `async put(stage, values, *, by)`, `async clear(stage)`; `InMemoryGateSettingsStore`, `PostgresGateSettingsStore`; routes `GET /api/v1/promotion/gates` → `{"stages": {stage: {"values", "defaults", "custom": bool}}, "bounds": {key: {"min","max","integer"}}}`, `PUT /api/v1/promotion/gates/{stage}` (all seven keys, extra=forbid, bounds checked → 422), `DELETE /api/v1/promotion/gates/{stage}`; scope `APPROVE_STRATEGY`. `_gated_transition(..., thresholds=)`; its 422 detail gains `"gates": [{"gate", "criteria", "actual", "reason"}]` for failed gates.

- [ ] **Step 1: Write the failing tests**: `test_gates_report_defaults_when_nothing_is_saved`; `test_saved_gates_are_used_by_the_next_advance` (save `min_trades: 1`, advance a 3-trade profitable run that fails at 30); `test_out_of_bounds_gates_are_refused` (`min_dsr: 1.5` → 422, GET unchanged); `test_unknown_gate_keys_are_refused`; `test_reset_returns_to_defaults`; `test_a_refusal_lists_each_failed_gate_with_threshold_and_actual`.
- [ ] **Step 2: Run** — Expected: FAIL (404 / missing key).
- [ ] **Step 3: Implement** migration, stores, routes, wiring in `create_app` (Postgres store when `use_postgres_store`, else in-memory), thresholds read inside `_advance`.
- [ ] **Step 4: Run** the promotion-svc suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat(promotion): gate thresholds stored per step and read on every advance; refusals list each gate`.

### Task 4: Trade without the gates

**Files:**
- Modify: `apps/promotion-svc/src/promotion_svc/{candidates,store,strategy_routes}.py`
- Test: `apps/promotion-svc/tests/test_skip_gates.py`

**Interfaces:**
- Produces: `CandidateArtifact.evaluation_report: EvaluationReport | None` (store round-trips `None` as `{}`); `POST /api/v1/promotion/strategies/{id}/skip-gates` body `{operator?: str, note?: str ≤500}` (scope `APPROVE_STRATEGY`) → state; the artifact has `stage="approved"`, `artifact_type="gates_skipped"`, `metadata={"gates_skipped": True, "note", "requested_by"}`; registry write with `gate_checks={"gates_skipped": True}` and notes naming the operator; state gains `"gates_skipped": bool` and evidence rows `"gates_skipped"`; `GET /api/v1/promotion/strategies/skipped` → `{"strategy_ids": [...]}` (active candidates whose approval artifact is a skip). Store method `async gates_skipped_names() -> list[str]`.

- [ ] **Step 1: Write the failing tests**: `test_skip_moves_a_proposed_strategy_to_approved_without_a_run`; `test_skip_from_backtested`; `test_skip_is_recorded_in_the_registry_as_gates_skipped`; `test_skip_twice_is_a_conflict` (409); `test_skip_of_a_retired_strategy_is_a_conflict`; `test_skipped_strategies_are_listed`; `test_a_store_round_trips_an_artifact_without_a_report` (in-memory; Postgres covered by an integration test marked `integration`).
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.** Declare `/skipped` before `/{strategy_id}` so the path does not match as an id.
- [ ] **Step 4: Run** the promotion-svc suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat(promotion): start a strategy on paper without the gates, recorded as such`.

### Task 5: Gateway routes and audit

**Files:**
- Modify: `apps/api-gateway/src/api_gateway/routes/strategies.py`, `apps/api-gateway/src/api_gateway/routes/query.py` (or an admin routes module that already owns `/api/v1/admin/*`)
- Test: `tests/unit/services/test_api_gateway_promotion_gates.py`, `tests/unit/services/test_api_gateway_strategy_promotion.py`

**Interfaces:**
- Consumes: Tasks 3–4 promotion-svc routes.
- Produces: `GET /api/v1/admin/promotion-gates`, `PUT /api/v1/admin/promotion-gates/{stage}`, `DELETE /api/v1/admin/promotion-gates/{stage}` (audit `promotion_gates_changed` / `promotion_gates_reset` with stage and values); `POST /api/v1/strategies/{id}/skip-gates {note?}` (audit `strategy_gates_skipped`); `/api/v1/dashboard/strategies` gains `"gates_skipped": {"strategy_ids": [...]}` (an error slot when promotion-svc fails, like `analytics`).

- [ ] **Step 1: Write the failing tests** for each route's forwarding, body, audit action, and the 422 passthrough; the dashboard aggregate test for the new key.
- [ ] **Step 2: Run** — Expected: FAIL (404).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest tests/unit/services -q` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(gateway): promotion gates and skip-gates, audited`.

### Task 6: Dashboard

**Files:**
- Create: `apps/dashboard/src/components/settings/PromotionGatesCard.tsx` (+ test), `apps/dashboard/src/components/strategies/GateFailures.tsx` (+ test), `apps/dashboard/src/components/strategies/SkipGates.tsx` (+ test)
- Modify: `src/api/client.ts` (an `ApiError extends Error` carrying `status` and `detail`; `getPromotionGates`, `savePromotionGates`, `resetPromotionGates`, `skipGates`; `PromotionState.gates_skipped`), `src/hooks/useStrategies.ts`, `PromotionPanel.tsx` (+ test), `src/lib/strategies.ts` (`StrategyRow.gatesSkipped`), `StrategiesPage.tsx` (+ test), `SettingsPage.tsx`, locales `en|tr/{strategy,settings}.json`

**Interfaces:**
- Consumes: Task 5 routes.
- Produces: `GateFailures({ error })` renders one `<li>` per failed gate from `ApiError.detail.gates` with a localized gate name, threshold and actual; falls back to `error.message`. `SkipGates({ strategyId })` button → dialog (confirm text, optional note ≤500) → `skipGates`. Marker text key `promotion.gatesSkipped`.

- [ ] **Step 1: Write the failing tests**: GateFailures lists "Minimum trades" with 30 and 20 from a structured detail, and falls back to the message for a plain one; SkipGates confirms before calling the API and sends the note; PromotionPanel shows SkipGates at `proposed`/`backtested`, not at `approved`, and the marker when `gates_skipped`; StrategiesPage row marker; PromotionGatesCard loads values, refuses an out-of-range field client-side, saves, resets.
- [ ] **Step 2: Run** `npx vitest run <files>` — Expected: FAIL.
- [ ] **Step 3: Implement.** The panel's stage line shows the two-step path.
- [ ] **Step 4: Run** `npx tsc -b --noEmit && npm run -s lint && npx vitest run` and `make -s check-i18n` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(dashboard): edit promotion gates in Settings, skip the gates, read a refusal`.

### Task 7: Docs, full checks

**Files:**
- Modify: `README.md` (Add your own strategy, steps 4–5), `docs/guides/strategy-end-to-end.md`, `docs/architecture/README.md`, `docs/architecture/system-design.svg` (via `gen.py`)

- [ ] **Step 1:** Rewrite the promotion steps: two runs, defaults, Settings → Promotion gates, the skip path and its marker; architecture README names the new table and routes; SVG wording if it names the stages.
- [ ] **Step 2: Run** `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest -m "not integration" -q && make -s leak-scan check-i18n check-clock check-lookahead` — Expected: all pass.
- [ ] **Step 3: Commit** `docs: two steps to paper trading, editable gates, skipping the gates`.

## Live check (asks the user first)

Migration 0007, restart, then: GET gates shows defaults; advance `nl-rsi-dip-v1`-style strategy to see the readable refusal; save `approved` values in Settings and see them used; skip-gates a test strategy, see the marker and runner decisions; retire it.
