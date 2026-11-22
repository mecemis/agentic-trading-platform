// What the whole board is being measured against, stated before any row.
//
// A Turkish fund's nominal return means nothing without these three numbers
// beside it: 40% is excellent against 31.8% inflation and merely average
// against a 40.0% deposit rate. Putting them at the top is what stops every
// green number below from reading as a win.

import { useTranslation } from 'react-i18next';
import type { FundBenchmark, FundRow } from '@/types/funds';
import { fmtPct } from '@/lib/format';

interface Props {
  readonly rows: readonly FundRow[];
  readonly benchmarks: readonly FundBenchmark[];
}

/** Trailing-year yardsticks, keyed by code. Other periods are stored but the
 *  board reads the one-year window. */
function oneYear(benchmarks: readonly FundBenchmark[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const b of benchmarks) {
    if (b.periyod === 12) out[b.benchmark_kod] = b.getiri;
  }
  return out;
}

export function FundsSummary({ rows, benchmarks }: Props) {
  const { t } = useTranslation('funds');
  const yardsticks = oneYear(benchmarks);
  const inflation = yardsticks.TUFE ?? null;
  const deposit = yardsticks['MEVDUAT FAIZI'] ?? null;
  const index = yardsticks.BIST100 ?? null;

  // Counted only over funds that HAVE a one-year figure. Including the ones
  // that do not would quietly report them as having failed to beat inflation.
  const measurable = rows.filter((r) => r.getiri_1y !== null);
  const beatInflation = inflation === null ? null : measurable.filter((r) => (r.getiri_1y as number) > inflation).length;
  const beatDeposit = deposit === null ? null : measurable.filter((r) => (r.getiri_1y as number) > deposit).length;
  // The disagreement the page exists to surface: a chart pointing up while the
  // fund loses ground to a savings account.
  const risingButLosing = rows.filter((r) => r.trend === 'yukari' && r.trend_nakit === 'asagi').length;

  return (
    <div className="funds-summary">
      <div className="funds-summary__yardsticks">
        <span className="funds-summary__label">{t('summary.measuredAgainst')}</span>
        <span className="funds-chip">
          {t('summary.inflation')} <strong>{fmtPct(inflation, 2)}</strong>
        </span>
        <span className="funds-chip">
          {t('summary.deposit')} <strong>{fmtPct(deposit, 2)}</strong>
        </span>
        <span className="funds-chip">
          {t('summary.index')} <strong>{fmtPct(index, 2)}</strong>
        </span>
      </div>
      <div className="funds-summary__counts">
        <span>
          {t('summary.beatInflation', { count: beatInflation ?? 0, total: measurable.length })}
        </span>
        <span>{t('summary.beatDeposit', { count: beatDeposit ?? 0, total: measurable.length })}</span>
        <span className="funds-summary__flag">{t('summary.risingButLosing', { count: risingButLosing })}</span>
      </div>
    </div>
  );
}
