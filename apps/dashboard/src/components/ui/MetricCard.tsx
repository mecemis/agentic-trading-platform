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

function ChangeIndicator({
  change,
  changePeriod,
}: {
  readonly change: number;
  readonly changePeriod?: string;
}) {
  const isPositive = change > 0;
  const arrow = isPositive ? '\u25B2' : '\u25BC';
  const sign = isPositive ? '+' : '';

  return (
    <span
      className={clsx(
        'metric-card__change',
        isPositive ? 'metric-card__change--positive' : 'metric-card__change--negative',
      )}
    >
      <span className="metric-card__arrow">{arrow}</span>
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
