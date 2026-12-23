// Payload shape behind the Strategies page, as the gateway serves it
// (GET /api/v1/dashboard/strategies). A part whose read failed arrives as a
// DownstreamError.
import type { DownstreamError } from '@/types/overview';
import type { PortfolioAnalyticsDto } from '@/types/portfolio';

/** Lifecycle stages, in promotion order (platform_models PromotionStage). */
export const STRATEGY_STAGES = [
  'proposed',
  'backtested',
  'walk_forward',
  'wf_validated',
  'sandbox',
  'sb_validated',
  'shadow',
  'sh_validated',
  'approved',
  'live',
  'retired',
] as const;

export type StrategyStage = (typeof STRATEGY_STAGES)[number];

/** strategy-registry GET /strategies (one item, fields the page reads) */
export interface RegistryStrategyDto {
  readonly id: string;
  readonly strategy_id: string;
  readonly name: string;
  readonly family: string;
  readonly version_major: number;
  readonly version_minor: number;
  readonly version_patch: number;
  readonly symbols: readonly string[];
  readonly intervals: readonly string[];
  readonly current_stage: string;
  readonly is_active: boolean;
  readonly deactivation_reason?: string | null;
  readonly max_allocation_pct: number;
  readonly created_by?: string;
  readonly description?: string | null;
}

export interface RegistryPage {
  readonly items: readonly RegistryStrategyDto[];
  readonly total: number;
}

export interface DashboardStrategies {
  readonly timestamp: string;
  readonly environment: string;
  readonly strategies: RegistryPage | DownstreamError;
  readonly analytics: PortfolioAnalyticsDto | DownstreamError;
  /** Strategies started on paper without the promotion gates. */
  readonly gates_skipped?: { readonly strategy_ids: readonly string[] } | DownstreamError;
}
