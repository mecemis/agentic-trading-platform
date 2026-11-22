import clsx from 'clsx';
import { useTranslation } from 'react-i18next';
import { usePriceStats } from '@/hooks/useCandles';
import { fmtPriceAuto } from '@/lib/format';
import type { PriceChange } from '@/lib/priceStats';

interface Props {
  readonly symbol: string;
  readonly exchange: string;
}

const PLACEHOLDER: readonly PriceChange[] = [
  { label: '24h', pct: null },
  { label: '7D', pct: null },
  { label: '30D', pct: null },
  { label: '1Y', pct: null },
];

function formatPct(pct: number): string {
  return `${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%`;
}

function direction(pct: number | null): 'up' | 'down' | 'flat' {
  if (pct === null || pct === 0) return 'flat';
  return pct > 0 ? 'up' : 'down';
}

/** Compact price header: last price + rolling change chips, derived from daily candles. */
export function PriceStatsBar({ symbol, exchange }: Props) {
  const { t } = useTranslation(['markets', 'common']);
  const { data, isLoading, isError } = usePriceStats({ symbol, exchange });
  const changes = data?.changes ?? PLACEHOLDER;

  return (
    <div className="price-stats" data-testid="price-stats">
      <div className="price-stats__headline">
        <span className="price-stats__symbol">{symbol}</span>
        <span className="price-stats__last">
          {data ? fmtPriceAuto(data.lastPrice) : isLoading ? '···' : t('common:states.notAvailable')}
        </span>
        {data && (
          <span className="price-stats__range" title={t('stats.rangeTitle')}>
            H {fmtPriceAuto(data.high)} · L {fmtPriceAuto(data.low)}
          </span>
        )}
      </div>

      <div className="price-stats__changes" role="group" aria-label={t('stats.ariaPriceChange')}>
        {changes.map((c) => (
          <div
            key={c.label}
            className={clsx('price-stats__chip', `price-stats__chip--${direction(c.pct)}`)}
          >
            <span className="price-stats__chip-label">{c.label}</span>
            <span className="price-stats__chip-val">{c.pct === null ? '—' : formatPct(c.pct)}</span>
          </div>
        ))}
      </div>

      {isError && <span className="price-stats__err">{t('stats.unavailable')}</span>}
    </div>
  );
}
