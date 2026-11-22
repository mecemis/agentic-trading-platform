// The detail page's centrepiece: three paths from the same starting point.
//
// All three are rebased to 100, because the question is not what the fund is
// worth but what it did with a lira relative to the two things that lira could
// otherwise have done — sat with its peers, or sat in a deposit account. In a
// currency losing a third of its value a year, a fund's own line tells you
// almost nothing on its own; 827 of 960 funds trend up on it.
//
// The cash line is drawn dashed. It is the one approximation on this chart —
// one deposit rate held flat across the window — and a dashed line is how a
// chart says "derived" without a footnote nobody reads.
//
// Animation is off. A 251-point line sweeping in over a second and a half
// delays the only thing the reader came for, and it replays on every window
// change. It also makes the chart render deterministically, which is what lets
// a screenshot verify it at all — recharts animates through
// requestAnimationFrame, and a backgrounded tab freezes that at frame zero, so
// an animated chart photographs as an empty one.

import { useTranslation } from 'react-i18next';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { FundSeriesPoint } from '@/types/funds';
import { COMPARE_COLORS, type ComparisonSeries } from '@/lib/fundCompare';
import { fmtDate } from '@/lib/format';

interface Props {
  readonly series: readonly FundSeriesPoint[];
  readonly peerMembers: number;
  readonly cashRatePct: number | null;
  readonly height?: number;
  /** Other funds, already rebased onto the same start date. Rebased by the
   *  caller rather than here, because the base has to be the one date every
   *  selected fund has a price for — a fact about the SET, not about a line. */
  readonly comparisons?: readonly ComparisonSeries[];
}

interface TooltipEntry {
  readonly dataKey?: string | number;
  readonly value?: number | null;
  readonly color?: string;
  readonly name?: string;
}

export function FundChart({ series, peerMembers, cashRatePct, height = 340, comparisons = [] }: Props) {
  const { t } = useTranslation('funds');

  // Comparison points are keyed by date so a fund that did not trade on a
  // session simply has no value there, rather than shifting into someone
  // else's row.
  const byDate = comparisons.map((c) => ({
    fonKodu: c.fonKodu,
    values: new Map(c.points.map((p) => [p.tarih, p.endeks])),
  }));

  const data = series.map((point) => ({
    tarih: point.tarih,
    fon: point.endeks,
    akran: point.akran_endeks,
    nakit: point.nakit_endeks,
    ...Object.fromEntries(byDate.map((c) => [c.fonKodu, c.values.get(point.tarih) ?? null])),
  }));

  const ChartTooltip = ({
    active,
    payload,
    label,
  }: {
    readonly active?: boolean;
    readonly payload?: readonly TooltipEntry[];
    readonly label?: string;
  }) => {
    if (!active || !payload?.length) return null;
    return (
      <div className="funds-chart__tooltip">
        <div className="funds-chart__tooltip-date">{fmtDate(label)}</div>
        {payload.map((entry) => (
          <div key={String(entry.dataKey)} style={{ color: entry.color }}>
            {entry.name}: {entry.value == null ? '–' : entry.value.toFixed(1)}
          </div>
        ))}
      </div>
    );
  };

  return (
    <div className="funds-chart">
      <ResponsiveContainer width="100%" height={height}>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 0 }}>
          <CartesianGrid stroke="var(--border-subtle)" vertical={false} />
          <XAxis
            dataKey="tarih"
            tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
            tickFormatter={(value: string) => fmtDate(value)}
            minTickGap={48}
          />
          <YAxis
            tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
            width={48}
            domain={['auto', 'auto']}
          />
          <Tooltip content={<ChartTooltip />} />
          <Legend wrapperStyle={{ fontSize: 12 }} />
          <Line
            type="monotone"
            dataKey="fon"
            name={t('chart.fund')}
            stroke="var(--color-primary)"
            strokeWidth={2}
            dot={false}
            connectNulls
            isAnimationActive={false}
          />
          {/* Only where a peer population exists. A fund the returns feed does
              not cover has no category, so offering "median of 0 funds" in the
              legend would name a line that is not there. */}
          {peerMembers > 0 && (
            <Line
              type="monotone"
              dataKey="akran"
              name={t('chart.peers', { count: peerMembers })}
              stroke="var(--text-secondary)"
              strokeWidth={1.5}
              dot={false}
              connectNulls
              isAnimationActive={false}
            />
          )}
          {cashRatePct !== null && (
            <Line
              type="monotone"
              dataKey="nakit"
              name={t('chart.cash', { rate: cashRatePct.toFixed(2) })}
              stroke="var(--color-yellow)"
              strokeWidth={1.5}
              strokeDasharray="5 4"
              dot={false}
              connectNulls
              isAnimationActive={false}
            />
          )}
          {/* Comparison funds last, so they draw over the reference lines
              rather than under them — they are what the reader added. */}
          {byDate.map((c, i) => (
            <Line
              key={c.fonKodu}
              type="monotone"
              dataKey={c.fonKodu}
              name={c.fonKodu}
              stroke={COMPARE_COLORS[i % COMPARE_COLORS.length]}
              strokeWidth={1.5}
              dot={false}
              connectNulls
              isAnimationActive={false}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
      <p className="text-muted funds-chart__note">{t('chart.note')}</p>
    </div>
  );
}
