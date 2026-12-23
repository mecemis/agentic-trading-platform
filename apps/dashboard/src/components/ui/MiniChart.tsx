import { AreaChart, Area, Tooltip, ResponsiveContainer } from 'recharts';
import clsx from 'clsx';

interface MiniChartDataPoint {
  readonly value: number;
  readonly timestamp?: string;
}

interface MiniChartProps {
  readonly data: ReadonlyArray<MiniChartDataPoint>;
  readonly color?: string;
  readonly height?: number;
  /** Pixels, or a CSS length; defaults to the full width of its container. */
  readonly width?: number | string;
  readonly showTooltip?: boolean;
  readonly className?: string;
}

function ChartTooltip({
  active,
  payload,
}: {
  readonly active?: boolean;
  readonly payload?: ReadonlyArray<{ readonly value: number }>;
}) {
  if (!active || payload == null || payload.length === 0) return null;

  return (
    <div className="mini-chart__tooltip">
      {payload[0].value.toLocaleString()}
    </div>
  );
}

export function MiniChart({
  data,
  color = 'var(--color-green)',
  height = 40,
  width = '100%',
  showTooltip = false,
  className,
}: MiniChartProps) {
  if (data.length === 0) return null;

  return (
    <div
      className={clsx('mini-chart', className)}
      style={{ width, height }}
    >
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={[...data]} margin={{ top: 0, right: 0, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id={`mini-chart-grad-${color.replace(/[^a-zA-Z0-9]/g, '')}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.3} />
              <stop offset="100%" stopColor={color} stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <Area
            type="monotone"
            dataKey="value"
            stroke={color}
            strokeWidth={1.5}
            fill={`url(#mini-chart-grad-${color.replace(/[^a-zA-Z0-9]/g, '')})`}
            isAnimationActive={false}
          />
          {showTooltip && (
            <Tooltip
              content={<ChartTooltip />}
              cursor={false}
            />
          )}
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
