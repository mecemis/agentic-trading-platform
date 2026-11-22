// Selected funds side by side, one row each, over every stored period.
//
// Separate from the returns table above it, which is one fund against its
// yardsticks. This one answers a different question — which of these funds did
// better — and the two would fight for the same rows if merged.
//
// The deposit and inflation rows are repeated at the bottom on purpose. A
// column of fund returns invites picking the largest, and in this market the
// largest is routinely below what cash paid over the same period.

import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { fmtPct } from '@/lib/format';
import type { FundBenchmark, FundRow } from '@/types/funds';

const PERIODS = [
  { key: 'getiri_1a', labelKey: 'period.1m', periyod: 1 },
  { key: 'getiri_3a', labelKey: 'period.3m', periyod: 3 },
  { key: 'getiri_6a', labelKey: 'period.6m', periyod: 6 },
  { key: 'getiri_ytd', labelKey: 'period.ytd', periyod: null },
  { key: 'getiri_1y', labelKey: 'period.1y', periyod: 12 },
  { key: 'getiri_3y', labelKey: 'period.3y', periyod: 36 },
  { key: 'getiri_5y', labelKey: 'period.5y', periyod: 60 },
] as const;

const DASH = '–';

interface Props {
  readonly funds: readonly FundRow[];
  readonly benchmarks: readonly FundBenchmark[];
}

export function FundCompareTable({ funds, benchmarks }: Props) {
  const { t } = useTranslation('funds');

  const yardstick = (kod: string, periyod: number | null): number | null => {
    if (periyod === null) return null;
    return benchmarks.find((b) => b.benchmark_kod === kod && b.periyod === periyod)?.getiri ?? null;
  };

  return (
    <table className="data-table funds-table">
      <thead>
        <tr>
          <th>{t('table.code')}</th>
          <th className="funds-col-name">{t('table.name')}</th>
          {PERIODS.map((p) => (
            <th key={p.key} className="funds-cell--num">
              {t(p.labelKey)}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {funds.map((fund) => (
          <tr key={fund.fon_kodu}>
            <td>
              <Link to={`/funds/${fund.fon_kodu}`} className="funds-code funds-code--link">
                {fund.fon_kodu}
              </Link>
            </td>
            <td className="funds-col-name">{fund.fon_unvan ?? DASH}</td>
            {PERIODS.map((p) => (
              <td key={p.key} className="funds-cell--num funds-num">
                {fmtPct(fund[p.key] as number | null, 1, { signed: true })}
              </td>
            ))}
          </tr>
        ))}
        {/* What the money could have done instead, on the same rows. */}
        {(['MEVDUAT FAIZI', 'TUFE'] as const).map((kod) => (
          <tr key={kod} className="funds-compare__yardstick">
            <td>
              <span className="funds-category">
                {t(kod === 'TUFE' ? 'yardstick.inflation' : 'yardstick.deposit')}
              </span>
            </td>
            <td className="funds-col-name text-muted">{t('compare.yardstickNote')}</td>
            {PERIODS.map((p) => (
              <td key={p.key} className="funds-cell--num funds-num text-muted">
                {fmtPct(yardstick(kod, p.periyod), 1, { signed: true })}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
