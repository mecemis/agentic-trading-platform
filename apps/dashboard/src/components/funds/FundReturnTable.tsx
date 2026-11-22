// Each period's return, beside what that same period's yardsticks did.
//
// This is the table the page exists for. A Turkish fund's return is not a
// number you can read on its own: 47% over a year is excellent against 31.8%
// inflation and mediocre against a 40.0% deposit rate, and both facts are true
// at once. So the fund's figure and the four things it could be compared to sit
// on one row, and the differences are computed here rather than stored.
//
// Two absences are shown as absences rather than filled in. The deposit rate is
// simply not published for the three- and five-year windows — the row does not
// come back from the source at all — and year-to-date has no trailing-window
// yardstick to compare against, because it is not a trailing window.

import { useTranslation } from 'react-i18next';
import type { FundBenchmark, FundRow } from '@/types/funds';
import { fmtPct } from '@/lib/format';

/** Return field on the fund row, paired with the benchmark period in months
 *  that covers the same span. `null` = no comparable trailing window. */
const PERIODS: readonly {
  readonly key: string;
  readonly labelKey: 'period.1m' | 'period.3m' | 'period.6m' | 'period.ytd' | 'period.1y' | 'period.3y' | 'period.5y';
  readonly field: keyof FundRow;
  readonly periyod: number | null;
}[] = [
  { key: '1a', labelKey: 'period.1m', field: 'getiri_1a', periyod: 1 },
  { key: '3a', labelKey: 'period.3m', field: 'getiri_3a', periyod: 3 },
  { key: '6a', labelKey: 'period.6m', field: 'getiri_6a', periyod: 6 },
  { key: 'ytd', labelKey: 'period.ytd', field: 'getiri_ytd', periyod: null },
  { key: '1y', labelKey: 'period.1y', field: 'getiri_1y', periyod: 12 },
  { key: '3y', labelKey: 'period.3y', field: 'getiri_3y', periyod: 36 },
  { key: '5y', labelKey: 'period.5y', field: 'getiri_5y', periyod: 60 },
];

/** Yardsticks, in the order they are worth reading: what money must beat to
 *  hold value, then what it must beat to have been worth the risk. */
const YARDSTICKS = ['TUFE', 'MEVDUAT FAIZI', 'BIST100', 'USD', 'ALTIN'] as const;

const YARDSTICK_LABEL: Record<(typeof YARDSTICKS)[number], 'yardstick.inflation' | 'yardstick.deposit' | 'yardstick.index' | 'yardstick.usd' | 'yardstick.gold'> = {
  TUFE: 'yardstick.inflation',
  'MEVDUAT FAIZI': 'yardstick.deposit',
  BIST100: 'yardstick.index',
  USD: 'yardstick.usd',
  ALTIN: 'yardstick.gold',
};

interface Props {
  readonly fund: FundRow;
  readonly benchmarks: readonly FundBenchmark[];
}

const DASH = '–';

function cell(value: number | null): JSX.Element {
  if (value === null || !Number.isFinite(value)) return <span className="text-muted">{DASH}</span>;
  const tone = value > 0 ? 'pos' : value < 0 ? 'neg' : '';
  return (
    <span className={tone ? `funds-num funds-num--${tone}` : 'funds-num'}>
      {fmtPct(value, 1, { signed: true })}
    </span>
  );
}

export function FundReturnTable({ fund, benchmarks }: Props) {
  const { t } = useTranslation('funds');

  // (periyod, code) → return, so a missing yardstick stays missing instead of
  // resolving to some other period's number.
  const lookup = new Map<string, number>();
  for (const b of benchmarks) lookup.set(`${b.periyod}|${b.benchmark_kod}`, b.getiri);

  return (
    <table className="data-table funds-returns">
      <thead>
        <tr>
          <th>{t('returns.period')}</th>
          <th className="funds-cell--num">{t('returns.fund')}</th>
          {YARDSTICKS.map((code) => (
            <th key={code} className="funds-cell--num">
              {t(`returns.vs`, { what: t(YARDSTICK_LABEL[code]) })}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {PERIODS.map((period) => {
          const raw = fund[period.field];
          const value = typeof raw === 'number' ? raw : null;
          return (
            <tr key={period.key}>
              <th scope="row">{t(period.labelKey)}</th>
              <td className="funds-cell--num">{cell(value)}</td>
              {YARDSTICKS.map((code) => {
                const yardstick = period.periyod === null ? undefined : lookup.get(`${period.periyod}|${code}`);
                const excess = value !== null && yardstick !== undefined ? value - yardstick : null;
                return (
                  <td key={code} className="funds-cell--num">
                    {cell(excess)}
                  </td>
                );
              })}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
