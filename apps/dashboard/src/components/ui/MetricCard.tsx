import clsx from 'clsx';

interface MetricCardProps {
  readonly label: string;
  readonly value: string | number;
  readonly change?: number;
  readonly changePeriod?: string;
  readonly prefix?: string;
  readonly suffix?: string;
  readonly variant?: 'default' | 'success' | 'danger' | 'warning';
  readonly loading?: boolean;
  readonly className?: string;
}

// No change is neither a rise nor a fall: it gets no arrow and a muted colour.
const DIRECTION_ARROW = { positive: '\u25B2', negative: '\u25BC', neutral: null } as const;

function ChangeIndicator({
  change,
  changePeriod,
}: {
  readonly change: number;
  readonly changePeriod?: string;
}) {
  const direction = change > 0 ? 'positive' : change < 0 ? 'negative' : 'neutral';
  const arrow = DIRECTION_ARROW[direction];
  const sign = direction === 'positive' ? '+' : '';

  return (
    <span className={clsx('metric-card__change', `metric-card__change--${direction}`)}>
      {arrow !== null && <span className="metric-card__arrow">{arrow}</span>}
      {sign}
      {change.toFixed(2)}%
      {changePeriod != null && (
        <span className="metric-card__period">{changePeriod}</span>
      )}
    </span>
  );
}

export function MetricCard({
  label,
  value,
  change,
  changePeriod,
  prefix,
  suffix,
  variant = 'default',
  loading = false,
  className,
}: MetricCardProps) {
  return (
    <div
      className={clsx(
        'metric-card',
        variant !== 'default' && `metric-card--${variant}`,
        loading && 'metric-card--loading',
        className,
      )}
    >
      <span className="metric-card__label">{label}</span>
      {loading ? (
        <div className="metric-card__skeleton" />
      ) : (
        <>
          <span className="metric-card__value">
            {prefix != null && <span className="metric-card__prefix">{prefix}</span>}
            {value}
            {suffix != null && <span className="metric-card__suffix">{suffix}</span>}
          </span>
          {change != null && (
            <ChangeIndicator change={change} changePeriod={changePeriod} />
          )}
        </>
      )}
    </div>
  );
}
