// Money in and out, by month.
//
// Separate from the price chart on purpose: the two answer different questions
// and putting flow on a second axis behind a price line is how a reader ends up
// comparing the shapes of two things that share no units.
//
// A month whose flow is null — a unit split restated the share count — is drawn
// as a gap with a marked axis label rather than a zero bar. A zero bar would
// claim no money moved.

import { useTranslation } from 'react-i18next';
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { FundMonthlyFlow } from '@/types/funds';
import { compactTry } from './columns';

interface Props {
  readonly flows: readonly FundMonthlyFlow[];
  readonly height?: number;
}

export function FundFlowChart({ flows, height = 200 }: Props) {
  const { t } = useTranslation('funds');
  const data = flows.map((flow) => ({
    ay: flow.ay.slice(0, 7),
    net: flow.net_akis,
    bolunme: flow.bolunme_var,
  }));
  const blocked = flows.filter((f) => f.bolunme_var).length;

  const ChartTooltip = ({
    active,
    payload,
    label,
  }: {
    readonly active?: boolean;
    readonly payload?: readonly { readonly payload?: { readonly net: number | null; readonly bolunme: boolean } }[];
    readonly label?: string;
  }) => {
    if (!active || !payload?.length) return null;
    const point = payload[0].payload;
    return (
      <div className="funds-chart__tooltip">
        <div className="funds-chart__tooltip-date">{label}</div>
        <div>
          {point?.net == null ? t('chart.flowBlocked') : `${compactTry(point.net)} ${t('chart.flowUnit')}`}
        </div>
      </div>
    );
  };

  return (
    <div className="funds-chart">
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 0 }}>
          <CartesianGrid stroke="var(--border-subtle)" vertical={false} />
          <XAxis dataKey="ay" tick={{ fill: 'var(--text-muted)', fontSize: 11 }} minTickGap={16} />
          <YAxis
            tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
            width={64}
            tickFormatter={(value: number) => compactTry(value)}
          />
          <Tooltip content={<ChartTooltip />} cursor={{ fill: 'var(--bg-hover)' }} />
          {/* Not animated, for the same reasons as the price chart: the bars
              are the content, and a rAF-driven reveal both delays them and
              makes the chart unphotographable. */}
          <Bar dataKey="net" name={t('chart.flow')} isAnimationActive={false}>
            {data.map((point) => (
              <Cell
                key={point.ay}
                fill={(point.net ?? 0) >= 0 ? 'var(--color-green)' : 'var(--color-red)'}
              />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      {blocked > 0 && <p className="text-muted funds-chart__note">{t('chart.flowSplitNote', { count: blocked })}</p>}
    </div>
  );
}
