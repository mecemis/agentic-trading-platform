// Column descriptors for the ranked squeeze table.
//
// Two scans share one table: crypto perps carry open-interest, funding and
// modelled liquidation fuel; US equities carry short interest, days-to-cover and
// Reg SHO short-volume flow. Neither set is a subset of the other, so the table
// takes a descriptor list rather than hard-coding thirteen <td>s and hiding
// half of them.
//
// A descriptor owns both how a column renders AND how it sorts. Keeping the two
// together is what stops the sort silently ordering by something other than
// what the reader is looking at — the classic failure of sortable tables where
// a formatted cell and its sort key drift apart.

import type { ParseKeys, TFunction } from 'i18next';
import type { ReactNode } from 'react';
import type { SqueezeVerdict } from '@/lib/squeezeVerdicts';
import type { SqueezeDirection, SqueezeMarket, SqueezeRow } from '@/types/squeeze';
import {
  AiCell,
  AiPlanCell,
  BAND_TONE,
  ExpectedMoveCell,
  PlanCell,
  ProbabilityCell,
  TapeCell,
  compactUsd,
  feature,
  num,
} from './cells';

/** Translator bound to the `squeeze` namespace — typed against the EN catalog,
 *  so a descriptor naming a key that does not exist fails the build. */
export type SqueezeTranslate = TFunction<'squeeze'>;
export type SqueezeKey = ParseKeys<'squeeze'>;

export interface SqueezeColumnContext {
  readonly direction: SqueezeDirection;
  readonly baseRate: number | null;
  readonly verdicts: Record<string, SqueezeVerdict>;
  /** Band label lookup, injected so the descriptors stay free of hooks. */
  readonly t: SqueezeTranslate;
}

export interface SqueezeColumn {
  readonly key: string;
  /** i18n key under the `squeeze` namespace. */
  readonly labelKey: SqueezeKey;
  readonly hintKey?: SqueezeKey;
  /**
   * Sort key for this column, or null when it is not orderable. Null VALUES
   * always sink regardless of direction — an uncalibrated row is not "zero
   * probability", and letting it sort as zero would put missing data at one end
   * of the table as though it were a finding.
   */
  readonly sortValue: ((row: SqueezeRow, ctx: SqueezeColumnContext) => number | null) | null;
  readonly render: (row: SqueezeRow, ctx: SqueezeColumnContext) => ReactNode;
  readonly className?: string;
}

const featureColumn = (
  key: string,
  labelKey: SqueezeKey,
  featureKey: string,
  render: (value: number | undefined, ctx: SqueezeColumnContext) => ReactNode,
): SqueezeColumn => ({
  key,
  labelKey,
  sortValue: (row) => feature(row, featureKey) ?? null,
  render: (row, ctx) => render(feature(row, featureKey), ctx),
});

const PROBABILITY: SqueezeColumn = {
  key: 'probability',
  labelKey: 'table.probability',
  // Uncalibrated rows sink rather than sorting as zero: "no measured
  // probability" and "a measured probability of zero" are different claims.
  sortValue: (row) => (row.calibrated ? row.p_squeeze_24h : null),
  render: (row, ctx) => <ProbabilityCell row={row} baseRate={ctx.baseRate} />,
};

const EXPECTED_MOVE: SqueezeColumn = {
  key: 'expectedMove',
  labelKey: 'table.expectedMove',
  hintKey: 'expectedMove.columnHint',
  sortValue: (row) => row.expected_move?.['24']?.typical_pct ?? null,
  render: (row, ctx) => <ExpectedMoveCell move={row.expected_move?.['24']} direction={ctx.direction} />,
  className: 'squeeze-col-move',
};

const MOVE: SqueezeColumn = {
  key: 'move',
  labelKey: 'table.move',
  hintKey: 'move.columnHint',
  // Sorted by how much of the qualifying move is already spent, so one click
  // separates setups that have not moved from ones that already ran.
  sortValue: (row) => row.evidence?.tape?.progress ?? null,
  render: (row, ctx) => <TapeCell tape={row.evidence?.tape} direction={ctx.direction} />,
};

const PLAN: SqueezeColumn = {
  key: 'plan',
  labelKey: 'table.plan',
  hintKey: 'plan.columnHint',
  // Sorted by reward-to-risk, which is the only scalar the three prices reduce
  // to. It is arithmetic on the levels, NOT evidence of an edge — the hint says
  // so, and the column exists to be read, not to rank the book by.
  sortValue: (row) => row.plan?.risk_reward ?? null,
  render: (row) => <PlanCell plan={row.plan} />,
  className: 'squeeze-col-plan',
};

const AI_PLAN: SqueezeColumn = {
  key: 'aiPlan',
  labelKey: 'table.aiPlan',
  hintKey: 'plan.aiColumnHint',
  // Not sortable: an unanalysed row and a row the model declined to level are
  // both empty here, and any ordering over that mixture would be meaningless.
  sortValue: null,
  render: (row, ctx) => <AiPlanCell verdict={ctx.verdicts[row.symbol]} />,
  className: 'squeeze-col-plan',
};

const AI: SqueezeColumn = {
  key: 'ai',
  labelKey: 'table.ai',
  hintKey: 'ai.columnHint',
  sortValue: (row, ctx) => ctx.verdicts[row.symbol]?.assessed_probability_pct ?? null,
  render: (row, ctx) => <AiCell verdict={ctx.verdicts[row.symbol]} />,
};

const SCORE: SqueezeColumn = {
  key: 'score',
  labelKey: 'table.score',
  sortValue: (row) => row.score,
  render: (row) => num(row.score, 3),
};

const BAND: SqueezeColumn = {
  key: 'band',
  labelKey: 'table.band',
  sortValue: null,
  render: (row, ctx) => (
    <span className="squeeze-band" style={{ color: BAND_TONE[row.band], borderColor: BAND_TONE[row.band] }}>
      {ctx.t(`band.${row.band}`)}
    </span>
  ),
};

const VOLATILITY = featureColumn('volatility', 'table.volatility', 'realized_vol_pct', (v) => `${num(v, 0)}%`);
const DISTANCE = featureColumn('distance', 'table.distance', 'distance_to_extreme_atr', (v) => num(v, 1));
const DAYS_TO_COVER = featureColumn('daysToCover', 'table.daysToCover', 'days_to_cover', (v) => num(v, 2));

/** Shared head: identity, the two measured forecasts, the tape, the level plans
 *  and the AI read. The measured plan sits directly beside the AI one so the
 *  operator reads them as a pair — the AI number is only interesting as a
 *  departure from a stated basis. */
const COMMON: SqueezeColumn[] = [PROBABILITY, EXPECTED_MOVE, MOVE, PLAN, AI_PLAN, AI, SCORE, BAND];

const CRYPTO: SqueezeColumn[] = [
  ...COMMON,
  featureColumn('oiZ', 'table.oiZ', 'oi_z', (v) => num(v, 1)),
  featureColumn('funding', 'table.funding', 'funding_annualized_pct', (v) => `${num(v, 1)}%`),
  DAYS_TO_COVER,
  featureColumn('fuel', 'table.fuel', 'modelled_fuel_5pct_usd', compactUsd),
  DISTANCE,
  VOLATILITY,
];

const EQUITY: SqueezeColumn[] = [
  ...COMMON,
  DAYS_TO_COVER,
  // Notional rather than % of float: float is not ingested, and inventing a
  // denominator would turn a published number into an estimate.
  featureColumn('shortNotional', 'table.shortNotional', 'short_notional_usd', compactUsd),
  featureColumn('shortInterestChg', 'table.shortInterestChg', 'short_interest_chg_pct', (v) =>
    v === undefined ? '—' : `${v > 0 ? '+' : ''}${num(v, 1)}%`,
  ),
  featureColumn('shortVolume', 'table.shortVolumeRatio', 'short_volume_ratio', (v) =>
    v === undefined ? '—' : `${num(v * 100, 0)}%`,
  ),
  featureColumn('adv', 'table.adv', 'adv_usd', compactUsd),
  // Short interest is semi-monthly and up to two weeks old. The age is a
  // column, not a footnote: it is the single biggest caveat on the tab, and a
  // reader comparing it against a live price has to see it on the same row.
  featureColumn('shortInterestAge', 'table.shortInterestAge', 'short_interest_age_days', (v, ctx) =>
    v === undefined ? '—' : ctx.t('table.daysSuffix', { days: num(v, 0) }),
  ),
  DISTANCE,
  VOLATILITY,
];

export function columnsFor(market: SqueezeMarket): SqueezeColumn[] {
  return market === 'equity' ? EQUITY : CRYPTO;
}
