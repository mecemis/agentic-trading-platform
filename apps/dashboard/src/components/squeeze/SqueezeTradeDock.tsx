// Order staging for one squeeze row: the suggested levels, in a real order form,
// with nothing sent.
//
// Two decisions carry the whole component.
//
// **The levels are recomputed, never taken from the row.** The ranked table
// renders hourly snapshots, and a snapshot's `last_close` drifts from the market
// all hour — 850.05 against a live 807 was the first case tried, a 5% gap. The
// plan's stop and target are derived FROM that close, so staging the row's own
// numbers would arm a stop measured against a price that no longer exists. The
// detail endpoint recomputes on read, and its plan and its price come from the
// same bar, so the staged levels and the price the operator is looking at are
// always the same market.
//
// **Nothing is sent, and nothing can be.** The dock fills stop and target and
// leaves SIZE empty; `TradePanel` disables submit without a size. So the button
// on the row cannot become an order without the operator typing a number and
// pressing Buy themselves. That is the property that makes a one-click affordance
// safe here, rather than a confirmation dialog bolted on afterwards.

import { useTranslation } from 'react-i18next';
import { TradePanel, type TradePrefill } from '@/components/trading/TradePanel';
import { useSqueezeDetail } from '@/hooks/useSqueeze';
import type { SqueezeDirection } from '@/types/squeeze';
import { levelPrice, levelValue } from './cells';

interface Props {
  readonly symbol: string;
  readonly direction: SqueezeDirection;
  readonly exchange: string;
  readonly onClose: () => void;
}

export function SqueezeTradeDock({ symbol, direction, exchange, onClose }: Props) {
  const { t } = useTranslation('squeeze');
  const { data, isLoading, isError } = useSqueezeDetail(symbol, direction, exchange);

  const plan = data?.plan ?? null;
  // The target staged is the conditional MEDIAN, not the p75: the take-profit
  // field accepts one number, and the median is the one the measurement
  // actually centres on. The full ladder stays visible in the drawer.
  const target = plan?.targets[1] ?? plan?.targets[0] ?? null;

  // A long flush pays going DOWN, and the manual order path only attaches
  // protection to a BUY. Staging a short-squeeze plan into a buy is coherent;
  // staging a long-flush plan into one would put the stop above the entry and
  // the target below it, which the server rejects and the operator should never
  // have been offered.
  const stageable = direction === 'short' && plan !== null && target !== null;

  const prefill: TradePrefill | undefined = stageable
    ? {
        // Rounded to the precision the note beside the form quotes, so the
        // staged value and the number the operator just read are one level.
        stopLoss: levelValue(plan.stop.price),
        takeProfit: levelValue(target.price),
        // Recomputed reads change the levels; the key changes with them so the
        // form re-stages rather than keeping a stale suggestion on screen.
        key: `${symbol}:${plan.stop.price}:${target.price}`,
      }
    : undefined;

  return (
    <section className="card squeeze-trade-dock" aria-label={t('trade.title', { symbol })}>
      <header className="squeeze-trade-dock__head">
        <h3>{t('trade.title', { symbol })}</h3>
        <button type="button" onClick={onClose}>
          {t('detail.close')}
        </button>
      </header>

      {isLoading && <p>{t('detail.loading')}</p>}
      {isError && <p className="text-red">{t('detail.error')}</p>}

      {data && (
        <>
          {stageable ? (
            <p className="callout squeeze-trade-dock__staged">
              {t('trade.staged', {
                stop: levelPrice(plan.stop.price),
                target: levelPrice(target.price),
                price: levelPrice(data.last_close),
              })}
            </p>
          ) : (
            <p className="callout callout--warn">
              {t(direction === 'long' ? 'trade.longUnavailable' : 'trade.noPlan')}
            </p>
          )}
          {/* Repeated here rather than assumed read upstream: this is the one
              place on the page where the levels stop being a reading and start
              being an order. */}
          <p className="text-muted squeeze-hint">{t('plan.notTradable')}</p>
          <p className="text-muted squeeze-hint">{t('trade.sizeHint')}</p>

          <TradePanel symbol={symbol} exchange={exchange} lastPrice={data.last_close} prefill={prefill} />
        </>
      )}
    </section>
  );
}
