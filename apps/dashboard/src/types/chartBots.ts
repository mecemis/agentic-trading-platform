// Chart-bot contracts: plan proposals (llm-research-svc via /api/v1/bot-plans)
// and bot lifecycle/preview (chart-bot-svc via /api/v1/chart-bots).
// Mirrors platform_models.bot_plan — keep field names in sync.

export type TradeSide = 'long' | 'short';
export type BotTemplate = 'zone_accumulate' | 'dca_accumulate' | 'hold' | 'breakout_follow' | 'freeform';
export type BotRiskProfile = 'conservative' | 'balanced' | 'aggressive';
// Runtime adaptation governance: the bot re-lays its ladder on its own
// ('autonomous') or parks out-of-envelope changes for operator sign-off ('approval').
export type AdaptationMode = 'autonomous' | 'approval';
export type PlanHorizon = 'intraday' | 'days' | 'weeks';
export type StopKind = 'fixed' | 'trailing';

export type BotStatus =
  | 'draft'
  | 'active'
  | 'paused'
  | 'completed'
  | 'invalidated'
  | 'stopped'
  | 'archived';

export interface EntryTranche {
  readonly price_low: number;
  readonly price_high: number;
  readonly weight: number;
  readonly rationale: string;
}

export interface ExitTranche {
  readonly price: number;
  readonly weight: number;
  readonly rationale: string;
}

export interface StopPlan {
  readonly price: number;
  readonly kind: StopKind;
  readonly trail_atr_mult: number | null;
  readonly rationale: string;
}

export interface BotTradePlan {
  readonly side: TradeSide;
  readonly thesis: string;
  readonly confidence: number;
  readonly horizon: PlanHorizon;
  readonly entry_ladder: readonly EntryTranche[];
  readonly exit_ladder: readonly ExitTranche[];
  readonly stop: StopPlan;
  readonly time_stop_bars: number;
  readonly invalidation_price: number;
  readonly invalidation_reason: string;
  readonly risks: readonly string[];
  readonly disclaimer: string;
}

export interface AdaptationEnvelope {
  readonly max_tranche_shift_atr: number;
  readonly max_tp_shift_atr: number;
  readonly min_replan_interval_minutes: number;
  readonly max_replans_per_day: number;
  readonly min_material_change_fraction: number;
}

export interface BotPlanProposal {
  readonly kind: 'bot_plan';
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: string;
  readonly template: BotTemplate;
  readonly risk_profile: BotRiskProfile;
  readonly source: 'llm' | 'deterministic_fallback';
  readonly last_close: number;
  readonly levels_included: boolean;
  readonly news_count: number;
  readonly plan: BotTradePlan;
  readonly envelope: AdaptationEnvelope;
  readonly snapshot_generated_at: string;
  readonly backend: string;
  readonly model: string;
  readonly prompt_version: string;
  // Present only on AI-decides proposals (the /auto endpoint).
  readonly selected_template?: BotTemplate;
  readonly selection_rationale?: string;
}

export interface BotPlanCatalog {
  readonly templates: readonly { readonly template: BotTemplate; readonly enabled: boolean }[];
  readonly risk_profiles: Readonly<
    Record<
      string,
      {
        readonly capital_fraction: number;
        readonly entry_tranches: readonly number[];
        readonly exit_tranches: readonly number[];
        readonly stop_atr_mult: number;
        readonly min_reward_risk: number;
        readonly time_stop_bars: number;
        readonly envelope: AdaptationEnvelope;
      }
    >
  >;
  readonly backends: readonly string[];
  readonly default_backend: string;
  readonly available: boolean;
}

export interface BotPreviewResult {
  readonly status: 'running' | 'completed' | 'stopped_out' | 'time_stopped';
  readonly candles: number;
  readonly entry_fills: number;
  readonly exit_fills: number;
  readonly invalidated: boolean;
  readonly realized_pnl: number;
  readonly unrealized_pnl: number;
  readonly fees_paid: number;
  readonly net_pnl: number;
  readonly return_on_capital_pct: number;
  readonly max_drawdown_quote: number;
  readonly bars_in_market: number;
  readonly final_position_qty: number;
  readonly events: readonly {
    readonly kind: string;
    readonly at: string;
    readonly price: number;
    readonly quantity: number;
    readonly tranche_idx: number | null;
    readonly note: string;
  }[];
}

export interface BotPreviewResponse {
  readonly kind: 'bot_preview';
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: string;
  readonly lookback_days: number;
  readonly capital_quote: number;
  readonly window_start: string;
  readonly window_end: string;
  readonly last_close: number;
  readonly result: BotPreviewResult;
}

export interface BotTrancheView {
  readonly kind: 'entry' | 'exit';
  readonly idx: number;
  readonly price_low: number | null;
  readonly price_high: number | null;
  readonly price: number | null;
  readonly weight: number;
  readonly state: 'waiting' | 'triggered' | 'filled' | 'cancelled';
  readonly intent_id: string | null;
  readonly filled_at: string | null;
}

export interface BotEventView {
  readonly kind: string;
  readonly payload: Record<string, unknown>;
  readonly created_at: string;
}

export interface BotSummary {
  readonly trades: number;
  readonly entry_fills: number;
  readonly exit_fills: number;
  readonly realized_pnl: number;
  readonly fees_paid: number;
  readonly net_realized_pnl: number;
  readonly position_qty: number;
  readonly avg_entry: number | null;
  readonly in_position: boolean;
  readonly engine_status: string | null;
  // Added on the single-bot detail (mark-to-market with the last close).
  readonly last_close?: number;
  readonly unrealized_pnl?: number;
  readonly total_pnl?: number;
}

// A §4.7 revision parked for operator approval (approval-mode bots only).
export interface PendingAdaptation {
  readonly proposal_id: string;
  readonly trigger: string;
  readonly reason: string;
  readonly revised_plan: BotTradePlan;
  readonly created_at: string;
}

export interface BotView {
  readonly bot_id: string;
  readonly symbol: string;
  readonly exchange: string;
  readonly template: BotTemplate;
  readonly risk_profile: BotRiskProfile;
  readonly environment: 'paper';
  readonly status: BotStatus;
  readonly capital_quote: number;
  readonly interval: string;
  readonly created_by: string;
  readonly created_at: string;
  readonly updated_at: string;
  readonly activated_at: string | null;
  readonly stopped_at: string | null;
  readonly plan_version: number | null;
  readonly plan_source: string | null;
  readonly adaptation_mode: AdaptationMode;
  readonly has_pending_adaptation: boolean;
  readonly summary: BotSummary;
  // Present on the detail view only.
  readonly plan?: BotTradePlan;
  readonly envelope?: AdaptationEnvelope;
  readonly provenance?: Record<string, unknown>;
  readonly last_replan_at?: string | null;
  readonly pending_adaptation?: PendingAdaptation | null;
  readonly tranches?: readonly BotTrancheView[];
  readonly events?: readonly BotEventView[];
}

export interface BotListResponse {
  readonly bots: readonly BotView[];
  readonly count: number;
}
