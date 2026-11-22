import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { MetricCard, DataTable, SectionHeader, EmptyState, LoadingSpinner } from '@/components/ui';
import type { Column } from '@/components/ui';
import { accountsApi, type AssetHolding, type HoldingsVenue, type WalletPosition } from '@/api/accounts';
import { VenueBadge } from '@/components/trading/VenueBadge';
import { VenuePicker } from '@/components/trading/VenuePicker';

/**
 * The wallet: one venue at a time, in full.
 *
 * This page absorbed the old "Holdings" page rather than the other way round.
 * What came across is what Holdings could do and this could not — the per-asset
 * breakdown, every exchange in one picker (including the ones the platform can
 * only read), and a portfolio total. What did NOT come across is its layout:
 * KPI cards and tables are the vocabulary here, and this is the page the
 * operator actually reads daily.
 *
 * The total counts REAL money only. A testnet wallet is play money the exchange
 * handed out; folding it into "what I have" overstates the figure by whatever
 * the sandbox was seeded with. Sandbox equity gets its own card, so it is
 * excluded without being hidden.
 */

const REFRESH_MS = 15_000;

type Lane = 'crypto' | 'equity';

function fmt(value: string | number, maximumFractionDigits = 2): string {
  const n = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(n) ? n.toLocaleString('en-US', { maximumFractionDigits }) : String(value);
}

function num(value: string | null | undefined): number {
  const n = Number(value ?? 0);
  return Number.isFinite(n) ? n : 0;
}

function pnlClass(value: string): string {
  const n = Number(value);
  if (!Number.isFinite(n) || n === 0) return '';
  return n > 0 ? 'text-green' : 'text-red';
}

function buildPositionColumns(t: TFunction<'trading'>): ReadonlyArray<Column<WalletPosition>> {
  return [
    { key: 'symbol', header: t('cols.symbol'), sortable: true },
    {
      key: 'side',
      header: t('cols.side'),
      render: (row) => (
        <span className={row.side === 'long' ? 'text-green' : 'text-red'}>{row.side.toUpperCase()}</span>
      ),
    },
    {
      key: 'quantity',
      header: t('cols.quantity'),
      align: 'right',
      render: (row) => <span className="font-mono">{fmt(row.quantity, 8)}</span>,
    },
    {
      key: 'avg_entry_price',
      header: t('cols.avgEntry'),
      align: 'right',
      render: (row) => (
        <span className="font-mono">{Number(row.avg_entry_price) > 0 ? `$${fmt(row.avg_entry_price)}` : '—'}</span>
      ),
    },
    {
      key: 'unrealized_pnl',
      header: t('cols.unrealizedPnl'),
      align: 'right',
      render: (row) => <span className={`font-mono ${pnlClass(row.unrealized_pnl)}`}>${fmt(row.unrealized_pnl)}</span>,
    },
  ];
}

/**
 * The asset breakdown, in the same table vocabulary as positions.
 *
 * ``quote_value`` is the exchange's OWN valuation and is null when the venue
 * reports none (Binance quotes no USD value for spot or futures assets). That
 * renders as "not valued" rather than as a zero, which would read as a
 * worthless holding instead of a missing number.
 */
function buildAssetColumns(t: TFunction<'trading'>): ReadonlyArray<Column<AssetHolding>> {
  return [
    { key: 'asset', header: t('cols.asset'), sortable: true },
    {
      key: 'free',
      header: t('cols.free'),
      align: 'right',
      render: (row) => <span className="font-mono">{fmt(row.free, 8)}</span>,
    },
    {
      key: 'locked',
      header: t('cols.locked'),
      align: 'right',
      render: (row) => (
        <span className={`font-mono ${num(row.locked) > 0 ? '' : 'text-muted'}`}>{fmt(row.locked, 8)}</span>
      ),
    },
    {
      key: 'total',
      header: t('cols.total'),
      align: 'right',
      sortable: true,
      render: (row) => <span className="font-mono">{fmt(row.total, 8)}</span>,
    },
    {
      key: 'quote_value',
      header: t('cols.value'),
      align: 'right',
      render: (row) =>
        row.quote_value === null ? (
          <span className="text-muted">{t('holdings.notValued')}</span>
        ) : (
          <span className="font-mono">${fmt(row.quote_value)}</span>
        ),
    },
  ];
}

export function AccountsPage() {
  const { t } = useTranslation('trading');
  const [lane, setLane] = useState<Lane>('crypto');
  //: Which exchange's wallet is on screen. Null = the default venue, so the
  //: page opens exactly as it did before a picker existed.
  const [pickedVenue, setPickedVenue] = useState<string | null>(null);
  const positionColumns = useMemo(() => buildPositionColumns(t), [t]);
  const assetColumns = useMemo(() => buildAssetColumns(t), [t]);
  const isEquity = lane === 'equity';

  // One call for every venue. The gateway fans out server-side, so switching
  // exchanges in the picker costs no round trip, and the totals cannot disagree
  // with the rows they were summed from.
  const holdingsQuery = useQuery({
    queryKey: ['accounts', 'holdings'],
    queryFn: accountsApi.holdings,
    refetchInterval: REFRESH_MS,
  });

  const data = holdingsQuery.data;
  const configured: readonly HoldingsVenue[] = (data?.venues ?? []).filter((v) => v.configured);
  const activeVenue = pickedVenue ?? data?.default_venue ?? null;
  const shown = configured.find((v) => v.venue === activeVenue) ?? configured[0];

  const balance = isEquity ? (data?.equity?.balance ?? null) : (shown?.balance ?? null);
  const positions: readonly WalletPosition[] = isEquity ? (data?.equity?.positions ?? []) : (shown?.positions ?? []);
  const assets: readonly AssetHolding[] = isEquity ? [] : (shown?.assets ?? []);

  // What the assets add up to, next to what the exchange says the account
  // holds. The two disagree on Binance futures with multi-asset margin off:
  // non-USDT holdings are real but do not count toward the USDT wallet balance.
  // Showing the sum makes that visible; overriding the exchange's own equity
  // figure would state something the exchange does not.
  const valuedSum = assets.reduce((sum, a) => sum + (a.quote_value === null ? 0 : num(a.quote_value)), 0);
  const unvaluedCount = assets.filter((a) => a.quote_value === null).length;
  const venueEquity = num(balance?.total_equity);
  // Material means "worth explaining", not "different": floating-point dust and
  // a cent of rounding are not a discrepancy the operator needs to read about.
  const equityGap =
    valuedSum > 0 && venueEquity > 0 && Math.abs(valuedSum - venueEquity) > Math.max(1, venueEquity * 0.01);

  return (
    <div className="page-grid">
      <SectionHeader title={t('wallet.title')} subtitle={isEquity ? t('wallet.subEquity') : t('wallet.subCrypto')} />

      <div className="seg" role="group" aria-label={t('wallet.ariaVenue')}>
        <button type="button" className="seg__btn" aria-pressed={!isEquity} onClick={() => setLane('crypto')}>
          {t('wallet.crypto')}
        </button>
        <button type="button" className="seg__btn" aria-pressed={isEquity} onClick={() => setLane('equity')}>
          {t('wallet.usEquities')}
        </button>
      </div>

      {/* Portfolio total, above the per-venue detail: the one number the page
          gets opened for. Real funds only — the sandbox card beside it is what
          keeps that exclusion visible rather than surprising. */}
      {!isEquity && data && (
        <div className="kpi-row">
          <MetricCard label={t('wallet.totalReal')} value={fmt(data.quote_total)} prefix="$" />
          {num(data.sandbox_total) > 0 && (
            <MetricCard label={t('wallet.totalSandbox')} value={fmt(data.sandbox_total ?? '0')} prefix="$" />
          )}
        </div>
      )}

      {/* Every venue the platform knows, not just the wired ones: an operator
          asking "why isn't Bybit here?" is worse served by absence than by a
          disabled chip that says NO KEY. */}
      {!isEquity && (data?.venues.length ?? 0) > 1 && (
        <VenuePicker
          venues={data?.venues ?? []}
          selected={activeVenue}
          onSelect={setPickedVenue}
          viewOnlyAllowed
          grouped
        />
      )}

      {!isEquity && (
        <div className="wallet-venue">
          <span className="text-muted">{t('wallet.venueLabel')}</span>
          <VenueBadge venue={shown} loading={holdingsQuery.isLoading} />
          {shown?.read_only === true && <span className="badge badge-blue">{t('holdings.viewOnly')}</span>}
          {shown && !shown.real_money && <span className="text-muted">{t('wallet.notRealMoney')}</span>}
          {shown?.counted_in_total === false && shown.balance !== null && (
            <span className="text-muted">
              {t('holdings.sharedWallet', { exchange: shown.exchange.toUpperCase() })}
            </span>
          )}
          {shown?.tradeable && (
            <Link className="wallet-venue__detail" to={`/accounts/${shown.venue}`}>
              {t('wallet.venueSettings')}
            </Link>
          )}
        </div>
      )}

      <p className="card text-muted">{isEquity ? t('wallet.noteEquity') : t('wallet.noteCrypto')}</p>

      {holdingsQuery.isError ? (
        <EmptyState
          title={t('wallet.unavailableTitle')}
          message={isEquity ? t('wallet.unreachablePortfolio') : t('wallet.unreachableExec')}
        />
      ) : holdingsQuery.isLoading ? (
        <LoadingSpinner />
      ) : !isEquity && shown?.error ? (
        // Listed but unreachable. Said here rather than rendering empty KPIs,
        // which would look like a zero balance.
        <EmptyState
          title={t('wallet.unavailableTitle')}
          message={t('holdings.venueUnavailable', { detail: shown.error })}
        />
      ) : (
        <>
          <div className="kpi-row">
            <MetricCard label={t('kpi.totalEquity')} value={balance ? fmt(balance.total_equity) : '—'} prefix="$" />
            <MetricCard
              label={t('kpi.availableBalance')}
              value={balance ? fmt(balance.available_balance) : '—'}
              prefix="$"
            />
            <MetricCard label={t('kpi.marginUsed')} value={balance ? fmt(balance.margin_used) : '—'} prefix="$" />
            <MetricCard label={t('kpi.unrealizedPnl')} value={balance ? fmt(balance.unrealized_pnl) : '—'} prefix="$" />
          </div>

          {!isEquity && (
            <>
              <SectionHeader title={t('wallet.assetsHeading')} />
              <DataTable
                columns={assetColumns}
                data={[...assets]}
                keyExtractor={(row) => row.asset}
                emptyMessage={t('wallet.noAssets')}
              />
              {assets.length > 0 && (
                <p className="assets-sum">
                  <span className="assets-sum__total">
                    {t('wallet.assetsSum', { amount: `$${fmt(valuedSum)}` })}
                  </span>
                  {unvaluedCount > 0 && (
                    <span className="text-muted">{t('wallet.assetsUnvalued', { count: unvaluedCount })}</span>
                  )}
                  {equityGap && (
                    <span className="text-muted">
                      {t('wallet.equityGap', { equity: `$${fmt(venueEquity)}` })}
                    </span>
                  )}
                </p>
              )}
            </>
          )}

          <SectionHeader title={t('wallet.openPositions')} />
          <DataTable
            columns={positionColumns}
            data={[...positions]}
            keyExtractor={(row) => row.symbol}
            emptyMessage={isEquity ? t('wallet.emptyEquity') : t('wallet.emptyCrypto')}
          />
        </>
      )}
    </div>
  );
}
