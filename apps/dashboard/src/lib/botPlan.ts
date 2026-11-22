// Mapping from a BotTradePlan to the chart rendering specs (orange, dashed)
// so the operator sees exactly where a bot would ladder in/out before — and
// while — it runs.

import i18n from '@/i18n';
import type { LevelLineSpec, ZoneSpec } from '@/types/market';
import type { BotTradePlan } from '@/types/chartBots';

/** Entry bands → orange accumulation-style zone bands. */
export function botPlanToZones(plan: BotTradePlan): ZoneSpec[] {
  return plan.entry_ladder.map((tranche) => ({
    low: tranche.price_low,
    high: tranche.price_high,
    kind: 'accumulation',
    source: 'bot',
  }));
}

/** TP ladder + stop + invalidation → orange dashed price lines. */
export function botPlanToLines(plan: BotTradePlan): LevelLineSpec[] {
  const tps: LevelLineSpec[] = plan.exit_ladder.map((tranche, idx) => ({
    price: tranche.price,
    kind: 'resistance',
    source: 'bot',
    label: i18n.t('trading:bots.chartTp', { n: idx + 1, pct: Math.round(tranche.weight * 100) }),
  }));
  const stop: LevelLineSpec = {
    price: plan.stop.price,
    kind: 'support',
    source: 'bot',
    label:
      plan.stop.kind === 'trailing'
        ? i18n.t('trading:bots.chartStopTrail', { m: plan.stop.trail_atr_mult })
        : i18n.t('trading:bots.chartStop'),
  };
  const invalidation: LevelLineSpec = {
    price: plan.invalidation_price,
    kind: 'support',
    source: 'bot',
    label: i18n.t('trading:bots.chartInvalidation'),
  };
  return [...tps, stop, invalidation];
}

/** Capital-weighted average entry of the ladder (band midpoints). */
export function weightedEntry(plan: BotTradePlan): number {
  const total = plan.entry_ladder.reduce((sum, t) => sum + t.weight, 0);
  return plan.entry_ladder.reduce((sum, t) => sum + ((t.price_low + t.price_high) / 2) * t.weight, 0) / total;
}

/**
 * Weighted reward/risk of the plan. null when there is no FULL fixed take-profit
 * ladder — a pure trailing exit (empty ladder) or a hybrid runner (take-profit
 * weights sum to < 1.0) has no single fixed reward target — or the risk leg is
 * non-positive.
 */
export function rewardRisk(plan: BotTradePlan): number | null {
  const entry = weightedEntry(plan);
  const risk = entry - plan.stop.price;
  const totalExit = plan.exit_ladder.reduce((sum, t) => sum + t.weight, 0);
  if (risk <= 0 || plan.exit_ladder.length === 0 || totalExit < 0.99) return null;
  const avgTp = plan.exit_ladder.reduce((sum, t) => sum + t.price * t.weight, 0) / totalExit;
  return (avgTp - entry) / risk;
}
