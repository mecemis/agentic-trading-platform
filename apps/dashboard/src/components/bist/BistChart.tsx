import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { useTranslation } from 'react-i18next';
import { fmtDate } from '@/lib/format';
import type { BistSeriesPoint } from '@/types/bist';

/**
 * One share's stored closes.
 *
 * A single line, not an index: unlike the fund chart there is no peer median to
 * draw against, and rebasing to 100 would hide the price the operator actually
 * knows the share by. The closes are back-adjusted by the source for splits and
 * dividends, which the page states rather than leaving the reader to assume.
 */
export function BistChart({
  series,
  height = 320,
}: {
  readonly series: readonly BistSeriesPoint[];
  readonly height?: number;
}) {
  const { t } = useTranslation('bist');
  const data = series.map((p) => ({ tarih: p.tarih, kapanis: p.kapanis }));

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
          <YAxis tick={{ fill: 'var(--text-muted)', fontSize: 11 }} width={56} domain={['auto', 'auto']} />
          <Tooltip
            contentStyle={{
              background: 'var(--surface-raised)',
              border: '1px solid var(--border-subtle)',
              fontSize: 12,
            }}
            labelFormatter={(value) => fmtDate(String(value))}
            formatter={(value: number) => [value.toFixed(2), t('chart.close')]}
          />
          <Line
            type="monotone"
            dataKey="kapanis"
            name={t('chart.close')}
            stroke="var(--color-primary)"
            strokeWidth={2}
            dot={false}
            connectNulls
            // Recharts draws with requestAnimationFrame, which Chrome freezes in
            // a background tab — the line never appears. Off, as everywhere here.
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
