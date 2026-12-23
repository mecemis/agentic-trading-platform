import type { TFunction } from 'i18next';
// Pure mapping from the gateway's strategies payload to what the Strategies
// page renders.
import { STRATEGY_STAGES } from '@/types/strategies';
import type { RegistryStrategyDto, StrategyStage } from '@/types/strategies';
import type { PortfolioAnalyticsDto } from '@/types/portfolio';

export interface StrategyRow {
  readonly id: string;
  readonly strategyId: string;
  readonly name: string;
  readonly family: string;
  readonly version: string;
  readonly stage: string;
  readonly symbols: string;
  readonly maxAllocationPct: number;
  readonly isActive: boolean;
  readonly deactivationReason: string | null;
  /** PnL contribution in the book; null when the strategy holds nothing. */
  readonly pnl: number | null;
  /** ``<backend>/<model>`` when a model drafted the rules; null for a person's strategy. */
  readonly draftedBy: string | null;
  readonly description: string | null;
  /** Started on paper without passing the promotion gates. */
  readonly gatesSkipped: boolean;
}

const DRAFT_PREFIX = 'llm-draft:';

// A type alias (not an interface) so it fits FilterBar's string record.
export type StrategyFilters = {
  readonly family: string;
  readonly stage: string;
};

function pnlByStrategy(analytics: PortfolioAnalyticsDto | null): ReadonlyMap<string, number> {
  return new Map((analytics?.strategy_exposures ?? []).map((s) => [s.strategy_id, Number(s.pnl_contribution)]));
}

export function strategyRows(
  items: readonly RegistryStrategyDto[],
  analytics: PortfolioAnalyticsDto | null,
  gatesSkipped: ReadonlySet<string> = new Set(),
): StrategyRow[] {
  const pnl = pnlByStrategy(analytics);
  return items.map((s) => ({
    id: s.id,
    strategyId: s.strategy_id,
    name: s.name,
    family: s.family,
    version: `v${s.version_major}.${s.version_minor}.${s.version_patch}`,
    stage: s.current_stage,
    symbols: s.symbols.join(', '),
    maxAllocationPct: s.max_allocation_pct,
    isActive: s.is_active,
    deactivationReason: s.deactivation_reason ?? null,
    pnl: pnl.get(s.strategy_id) ?? null,
    draftedBy: s.created_by?.startsWith(DRAFT_PREFIX) ? s.created_by.slice(DRAFT_PREFIX.length) : null,
    description: s.description ?? null,
    gatesSkipped: gatesSkipped.has(s.strategy_id),
  }));
}

export function stageCounts(rows: readonly StrategyRow[]): Readonly<Record<StrategyStage, number>> {
  const counts = Object.fromEntries(STRATEGY_STAGES.map((s) => [s, 0])) as Record<StrategyStage, number>;
  return rows.reduce(
    (acc, r) => (r.stage in acc ? { ...acc, [r.stage]: acc[r.stage as StrategyStage] + 1 } : acc),
    counts,
  );
}

export function combinedPnl(analytics: PortfolioAnalyticsDto): number {
  return analytics.strategy_exposures.reduce((sum, s) => sum + Number(s.pnl_contribution), 0);
}

export function familyOptions(rows: readonly StrategyRow[]): string[] {
  return [...new Set(rows.map((r) => r.family))].sort();
}

export function filterStrategies(rows: readonly StrategyRow[], filters: StrategyFilters): StrategyRow[] {
  return rows.filter(
    (r) =>
      (filters.family === '' || r.family === filters.family) && (filters.stage === '' || r.stage === filters.stage),
  );
}

/** A deactivation reason ("manual", …) in the UI language; an unknown one shows as it came. */
export function reasonText(t: TFunction<'strategy'>, reason: string): string {
  return t(`reason.${reason}`, { defaultValue: reason.replace(/_/g, ' ') });
}
