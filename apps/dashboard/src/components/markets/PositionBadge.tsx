import clsx from 'clsx';
import type { ChartPosition, SignalEnvironment } from '@/types/market';

interface Props {
  readonly positions: readonly ChartPosition[];
  readonly environment: SignalEnvironment;
}

function formatPrice(n: number): string {
  const digits = n >= 1000 ? 2 : n >= 1 ? 4 : 8;
  return n.toLocaleString('en-US', { maximumFractionDigits: digits });
}

/** Prominent open-position summary (side / size / uPnL) for the charted pair. */
export function PositionBadge({ positions, environment }: Props) {
  if (positions.length === 0) return null;

  return (
    <div className="position-badge" data-testid="position-badge">
      {positions.map((p) => {
        const up = p.unrealized_pnl >= 0;
        return (
          <div
            key={p.strategy_id}
            className={clsx('position-badge__item', up ? 'position-badge__item--up' : 'position-badge__item--down')}
          >
            <span className="position-badge__head">
              <span className={clsx('position-badge__side', `position-badge__side--${p.side}`)}>
                {p.side.toUpperCase()}
              </span>
              <span className="position-badge__env">{environment}</span>
            </span>
            <span className="position-badge__size">
              {p.quantity} @ {formatPrice(p.avg_entry_price)}
            </span>
            <span className="position-badge__pnl">
              {up ? '+' : ''}
              {p.unrealized_pnl.toFixed(2)} <span className="position-badge__pnl-label">uPnL</span>
            </span>
          </div>
        );
      })}
    </div>
  );
}
