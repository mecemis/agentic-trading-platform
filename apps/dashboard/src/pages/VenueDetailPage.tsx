import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { accountsApi, type VenueDetail, type WalletPosition } from '@/api/accounts';
import { VenueBadge } from '@/components/trading/VenueBadge';
import { EmptyState, LoadingSpinner } from '@/components/ui';

/**
 * One exchange, in full.
 *
 * The Holdings page answers "where is my money?" across venues; this answers
 * "what exactly is going on at this one?" — balance, every position, and the
 * arming state that decides whether an order would even be accepted.
 *
 * The caps block is the part that does not exist anywhere else. An operator
 * about to trade a venue needs to know it is armed, what the whitelist allows,
 * and how much of today's budget is already spent — those are the three ways an
 * order gets refused by our own guard rather than by the exchange.
 */

const REFRESH_MS = 15_000;

function fmt(value: string | number, dp = 2): string {
  const n = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(n) ? n.toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp }) : '—';
}

function fmtQty(value: string): string {
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString('en-US', { maximumFractionDigits: 8 }) : value;
}

function num(value: string | null | undefined): number {
  const n = Number(value ?? 0);
  return Number.isFinite(n) ? n : 0;
}

const EXCHANGE_NAMES: Record<string, string> = {
  binance: 'Binance',
  binance_tr: 'Binance TR',
  bybit: 'Bybit',
  okx: 'OKX',
  alpaca: 'Alpaca',
};

function exchangeName(exchange: string): string {
  return EXCHANGE_NAMES[exchange] ?? exchange.charAt(0).toUpperCase() + exchange.slice(1);
}

function PositionsTable({ positions }: { readonly positions: readonly WalletPosition[] }) {
  const { t } = useTranslation('trading');
  if (positions.length === 0) {
    return <p className="sheet__empty">{t('venueDetail.noPositions')}</p>;
  }
  return (
    <div className="venue-detail__table-wrap">
      <table className="venue-detail__table">
        <thead>
          <tr>
            <th>{t('venueDetail.symbol')}</th>
            <th>{t('venueDetail.side')}</th>
            <th className="num">{t('venueDetail.quantity')}</th>
            <th className="num">{t('venueDetail.entry')}</th>
            <th className="num">{t('venueDetail.notional')}</th>
            <th className="num">{t('kpi.unrealizedPnl')}</th>
          </tr>
        </thead>
        <tbody>
          {positions.map((p) => {
            const pnl = num(p.unrealized_pnl);
            const entry = num(p.avg_entry_price);
            return (
              <tr key={p.symbol}>
                <td className="venue-detail__sym">{p.symbol}</td>
                <td>
                  <span className={`assets__side assets__side--${p.side}`}>{p.side.toUpperCase()}</span>
                </td>
                <td className="num">{fmtQty(p.quantity)}</td>
                {/* A spot holding has no cost basis — 0 means unknown, and a
                    dash says that better than a confident 0.00 would. */}
                <td className="num">{entry > 0 ? fmt(entry) : '—'}</td>
                <td className="num">{entry > 0 ? fmt(num(p.quantity) * entry) : '—'}</td>
                <td className={`num ${pnl === 0 ? '' : pnl > 0 ? 'text-green' : 'text-red'}`}>
                  {pnl >= 0 ? '+' : ''}
                  {fmt(pnl)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function CapsBlock({ venue }: { readonly venue: VenueDetail }) {
  const { t } = useTranslation('trading');
  const queryClient = useQueryClient();
  const caps = venue.caps;
  const [editing, setEditing] = useState(false);
  const [perOrder, setPerOrder] = useState('');
  const [perDay, setPerDay] = useState('');
  const [whitelist, setWhitelist] = useState('');
  const [error, setError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      accountsApi.setVenueCaps(venue.venue, {
        max_order_notional_quote: Number(perOrder),
        max_daily_notional_quote: Number(perDay),
        symbol_whitelist: whitelist
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
      }),
    onSuccess: () => {
      setEditing(false);
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ['accounts', 'venue-detail', venue.venue] });
    },
    onError: (err: Error) => setError(err.message),
  });

  const clearMutation = useMutation({
    mutationFn: () => accountsApi.clearVenueCaps(venue.venue),
    onSuccess: () => {
      setEditing(false);
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ['accounts', 'venue-detail', venue.venue] });
    },
    onError: (err: Error) => setError(err.message),
  });

  function startEditing() {
    // Seeded from what is actually enforced, not from the configured value —
    // otherwise "edit" would silently revert an override the operator set.
    setPerOrder(String(caps?.max_order_notional_quote ?? 0));
    setPerDay(String(caps?.max_daily_notional_quote ?? 0));
    setWhitelist((caps?.symbol_whitelist ?? []).join(', '));
    setError(null);
    setEditing(true);
  }

  if (caps === null) {
    return <p className="sheet__empty">{t('venueDetail.noCaps')}</p>;
  }

  const spent = num(caps.spent_today_quote);
  const dayCap = caps.max_daily_notional_quote;
  const usedPct = dayCap > 0 ? Math.min(100, (spent / dayCap) * 100) : 0;

  return (
    <>
      <div className={`venue-detail__arm${caps.armed ? ' venue-detail__arm--on' : ''}`}>
        {caps.armed ? t('venueDetail.armed') : t('venueDetail.notArmed')}
      </div>

      <dl className="sheet__stats">
        <div>
          <dt>{t('venueDetail.perOrderCap')}</dt>
          <dd>{caps.max_order_notional_quote > 0 ? fmt(caps.max_order_notional_quote) : '—'}</dd>
        </div>
        <div>
          <dt>{t('venueDetail.perDayCap')}</dt>
          <dd>{dayCap > 0 ? fmt(dayCap) : '—'}</dd>
        </div>
        <div>
          <dt>{t('venueDetail.spentToday')}</dt>
          <dd>{fmt(spent)}</dd>
        </div>
        <div>
          <dt>{t('venueDetail.whitelistSize')}</dt>
          <dd>{caps.symbol_whitelist.length}</dd>
        </div>
      </dl>

      {dayCap > 0 && (
        <div className="venue-detail__budget" title={t('venueDetail.budgetTitle', { pct: usedPct.toFixed(1) })}>
          <div className="venue-detail__budget-fill" style={{ width: `${usedPct}%` }} />
        </div>
      )}

      {caps.symbol_whitelist.length > 0 ? (
        <ul className="venue-detail__whitelist">
          {caps.symbol_whitelist.map((symbol) => (
            <li key={symbol}>{symbol}</li>
          ))}
        </ul>
      ) : (
        // Not cosmetic: an empty whitelist means every opening order is refused,
        // and it looks exactly like a broken adapter from the outside.
        <p className="venue-detail__warn">{t('venueDetail.emptyWhitelist')}</p>
      )}

      {caps.updated_by && (
        <p className="venue-detail__override">
          {t('venueDetail.overrideBy', { who: caps.updated_by, when: caps.updated_at ?? '' })}
        </p>
      )}

      {editing ? (
        <form
          className="venue-detail__caps-form"
          onSubmit={(e) => {
            e.preventDefault();
            mutation.mutate();
          }}
        >
          <label>
            <span>{t('venueDetail.perOrderCap')}</span>
            <input
              type="number"
              min="0"
              step="any"
              value={perOrder}
              onChange={(e) => setPerOrder(e.target.value)}
            />
          </label>
          <label>
            <span>{t('venueDetail.perDayCap')}</span>
            <input type="number" min="0" step="any" value={perDay} onChange={(e) => setPerDay(e.target.value)} />
          </label>
          <label className="venue-detail__caps-wide">
            <span>{t('venueDetail.whitelistLabel')}</span>
            <input
              type="text"
              value={whitelist}
              onChange={(e) => setWhitelist(e.target.value)}
              placeholder="BTC-USDT, ETH-USDT"
            />
          </label>
          {/* Stated at the point of edit, not buried in docs: the guard compares
              the intent symbol before the adapter rewrites it, so exchange form
              matches nothing and silently refuses every opening order. */}
          <p className="venue-detail__caps-hint">{t('venueDetail.whitelistHint')}</p>
          {error !== null && <p className="venue-detail__warn">{error}</p>}
          <div className="venue-detail__caps-actions">
            <button type="submit" className="btn btn-primary" disabled={mutation.isPending}>
              {mutation.isPending ? t('venueDetail.saving') : t('venueDetail.save')}
            </button>
            <button type="button" className="btn" onClick={() => setEditing(false)} disabled={mutation.isPending}>
              {t('venueDetail.cancel')}
            </button>
            {caps.updated_by !== undefined && caps.updated_by !== '' && (
              // Only offered when an override exists — otherwise there is
              // nothing to revert to and the button would be a no-op.
              <button
                type="button"
                className="btn"
                onClick={() => clearMutation.mutate()}
                disabled={clearMutation.isPending || mutation.isPending}
              >
                {t('venueDetail.revertToConfigured')}
              </button>
            )}
          </div>
        </form>
      ) : (
        <button type="button" className="btn venue-detail__edit" onClick={startEditing}>
          {t('venueDetail.editCaps')}
        </button>
      )}

      {/* Says what this form cannot do, where someone might expect it to. */}
      <p className="venue-detail__caps-hint">{t('venueDetail.armingNote')}</p>
    </>
  );
}

export function VenueDetailPage() {
  const { t } = useTranslation('trading');
  const { venueId = '' } = useParams<{ venueId: string }>();

  const query = useQuery({
    queryKey: ['accounts', 'venue-detail', venueId],
    queryFn: () => accountsApi.venueDetail(venueId),
    refetchInterval: REFRESH_MS,
    enabled: venueId.length > 0,
  });

  if (query.isLoading) return <LoadingSpinner size="lg" />;
  if (query.isError || query.data === undefined) {
    return (
      <div className="page-grid">
        <EmptyState title={t('venueDetail.unavailableTitle')} message={t('venueDetail.unavailableMessage')} />
      </div>
    );
  }

  const venue = query.data;
  const positions = venue.positions;
  const pnl = positions.reduce((sum, p) => sum + num(p.unrealized_pnl), 0);

  return (
    <div className="venue-detail">
      <Link className="venue-detail__back" to="/accounts">
        {t('venueDetail.backToHoldings')}
      </Link>

      <header className="venue-detail__hero">
        <div className="venue-detail__ident">
          <h1 className="venue-detail__name">
            {exchangeName(venue.exchange)}
            <span className="venue-detail__market">
              {venue.market_type === 'spot' ? t('venue.spot') : t('venue.perp')}
            </span>
          </h1>
          <VenueBadge venue={venue} />
          {venue.configured === false && <span className="badge badge-purple">{t('venue.noKey')}</span>}
          {venue.is_default && <span className="badge">{t('venueDetail.defaultVenue')}</span>}
        </div>

        <div className="venue-detail__figure">
          <span className="venue-detail__equity">{venue.balance ? fmt(venue.balance.total_equity) : '—'}</span>
          <span className="venue-detail__unit">USDT</span>
        </div>
      </header>

      {venue.configured === false ? (
        <p className="venue-detail__warn">{t('venueDetail.notConnected')}</p>
      ) : venue.error !== null ? (
        <p className="sheet__error">{t('holdings.venueUnavailable', { detail: venue.error })}</p>
      ) : (
        <>
          <section className="venue-detail__section" aria-labelledby="vd-balance">
            <h2 className="venue-detail__section-title" id="vd-balance">
              {t('venueDetail.balance')}
            </h2>
            <dl className="sheet__stats">
              <div>
                <dt>{t('kpi.availableBalance')}</dt>
                <dd>{venue.balance ? fmt(venue.balance.available_balance) : '—'}</dd>
              </div>
              <div>
                <dt>{t('kpi.marginUsed')}</dt>
                <dd>{venue.balance ? fmt(venue.balance.margin_used) : '—'}</dd>
              </div>
              <div>
                <dt>{t('holdings.openPositions')}</dt>
                <dd>{positions.length}</dd>
              </div>
              <div>
                <dt>{t('kpi.unrealizedPnl')}</dt>
                <dd className={pnl === 0 ? '' : pnl > 0 ? 'text-green' : 'text-red'}>
                  {pnl >= 0 ? '+' : ''}
                  {fmt(pnl)}
                </dd>
              </div>
            </dl>
          </section>

          <section className="venue-detail__section" aria-labelledby="vd-positions">
            <h2 className="venue-detail__section-title" id="vd-positions">
              {t('venueDetail.positions')}
            </h2>
            <PositionsTable positions={positions} />
          </section>

          <section className="venue-detail__section" aria-labelledby="vd-caps">
            <h2 className="venue-detail__section-title" id="vd-caps">
              {t('venueDetail.caps')}
            </h2>
            <CapsBlock venue={venue} />
          </section>
        </>
      )}
    </div>
  );
}
