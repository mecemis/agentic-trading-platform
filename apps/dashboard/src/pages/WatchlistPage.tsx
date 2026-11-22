import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router-dom';
import {
  ConfirmDialog,
  DataTable,
  EmptyState,
  FilterBar,
  SectionHeader,
  type Column,
} from '@/components/ui';
import { WatchlistNoteCell } from '@/components/watchlist/WatchlistNoteCell';
import {
  useAddWatchlistEntry,
  useRemoveWatchlistEntry,
  useRefreshWatchlistEntry,
  useWatchlist,
} from '@/hooks/useWatchlist';
import {
  filterEntries,
  formatPct,
  formatPrice,
  formatTimestamp,
  marketOf,
  pctTone,
  sortEntries,
  trackingIntervalOf,
} from '@/lib/watchlistFormat';
import type { WatchlistEntry, WatchlistSort } from '@/types/watchlist';
import type { WatchlistMarket } from '@/lib/watchlistFormat';

const SORT_OPTIONS = [
  { value: 'newest', label: 'watchlist.sortNewest' },
  { value: 'top_gainers', label: 'watchlist.sortTopGainers' },
  { value: 'top_losers', label: 'watchlist.sortTopLosers' },
  { value: 'symbol', label: 'watchlist.sortSymbol' },
] as const;

// Venues offered per tab. The add form must not let a US ticker be sent to a
// crypto venue: the API rejects it as a malformed pair, which is how equities
// watched from the Squeeze Radar silently never appeared.
const VENUES: Record<WatchlistMarket, readonly string[]> = {
  crypto: ['binance', 'binance_spot'],
  equity: ['alpaca'],
  bist: ['bist'],
};

//: The tab shown when the URL says nothing. Named so the writer and the reader
//: below cannot disagree about which market is the implicit one.
const DEFAULT_MARKET: WatchlistMarket = 'crypto';

const PLACEHOLDER: Record<WatchlistMarket, string> = {
  crypto: 'BTC-USDT',
  equity: 'NVDA',
  bist: 'THYAO',
};

function PctCell({ pct }: { readonly pct: number }) {
  return <span className={`watchlist__pct watchlist__pct--${pctTone(pct)}`}>{formatPct(pct)}</span>;
}

function parseSort(raw: string): WatchlistSort {
  return SORT_OPTIONS.some((o) => o.value === raw) ? (raw as WatchlistSort) : 'newest';
}

export function WatchlistPage() {
  const { t } = useTranslation('markets');
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedMarket = searchParams.get('market');
  const market: WatchlistMarket =
    requestedMarket === 'equity' || requestedMarket === 'bist' ? requestedMarket : DEFAULT_MARKET;
  const [symbolInput, setSymbolInput] = useState('');
  const [exchange, setExchange] = useState<string>(VENUES.crypto[0]);
  const [search, setSearch] = useState('');
  const [sort, setSort] = useState<WatchlistSort>('newest');
  const [pendingRemove, setPendingRemove] = useState<WatchlistEntry | null>(null);
  //: Ticked rows, by entry id. Ids rather than symbols: the same ticker can be
  //: watched on two venues, and removing "the AAPL one" would be ambiguous.
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [bulkOpen, setBulkOpen] = useState(false);

  const watchlist = useWatchlist();
  const addEntry = useAddWatchlistEntry();
  const removeEntry = useRemoveWatchlistEntry();
  const refreshEntry = useRefreshWatchlistEntry();

  // Crypto and equities are separated rather than mixed: they trade on
  // different clocks and different bars, so a single sorted list puts a row
  // that updated 30 seconds ago next to one that updates once a session.
  const byMarket = useMemo(
    () => (watchlist.data?.entries ?? []).filter((entry) => marketOf(entry) === market),
    [watchlist.data, market],
  );

  const counts = useMemo(() => {
    const all = watchlist.data?.entries ?? [];
    return {
      crypto: all.filter((entry) => marketOf(entry) === 'crypto').length,
      equity: all.filter((entry) => marketOf(entry) === 'equity').length,
      bist: all.filter((entry) => marketOf(entry) === 'bist').length,
    };
  }, [watchlist.data]);

  const entries = useMemo(
    () => sortEntries(filterEntries(byMarket, search), sort),
    [byMarket, search, sort],
  );

  const selectMarket = (next: WatchlistMarket) => {
    setExchange(VENUES[next][0]);
    setSymbolInput('');
    setSelected(new Set());
    setSearchParams(
      (params) => {
        const copy = new URLSearchParams(params);
        // Every market except the default writes itself into the URL. This used
        // to name 'equity' explicitly and delete the param for anything else,
        // so adding a third tab made it un-clickable: BIST fell into the delete
        // branch and the page read back the crypto default.
        if (next === DEFAULT_MARKET) copy.delete('market');
        else copy.set('market', next);
        return copy;
      },
      { replace: true },
    );
  };

  const handleAdd = (event: React.FormEvent) => {
    event.preventDefault();
    const symbol = symbolInput.trim().toUpperCase();
    if (symbol === '' || addEntry.isPending) return;
    addEntry.mutate(
      { symbol, exchange },
      { onSuccess: () => setSymbolInput('') },
    );
  };

  const handleRemoveConfirmed = () => {
    if (pendingRemove === null) return;
    removeEntry.mutate(pendingRemove.entry_id, { onSettled: () => setPendingRemove(null) });
  };

  const toggleRow = (entryId: string) => {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(entryId)) next.delete(entryId);
      else next.add(entryId);
      return next;
    });
  };

  //: The header tick applies to the rows currently VISIBLE, not to the whole
  //: watchlist. A filtered list that silently selected hidden rows would delete
  //: things the operator never saw.
  const visibleIds = useMemo(() => entries.map((entry) => entry.entry_id), [entries]);
  const selectedVisible = useMemo(
    () => visibleIds.filter((id) => selected.has(id)),
    [visibleIds, selected],
  );
  const allVisibleSelected = visibleIds.length > 0 && selectedVisible.length === visibleIds.length;

  const toggleAllVisible = () => {
    setSelected((current) => {
      const next = new Set(current);
      if (allVisibleSelected) visibleIds.forEach((id) => next.delete(id));
      else visibleIds.forEach((id) => next.add(id));
      return next;
    });
  };

  //: Naming what is about to go is the point of the dialog, but sixty tickers
  //: is not a sentence — past a handful it says how many more.
  const bulkSymbolList = useMemo(() => {
    const symbols = entries
      .filter((entry) => selected.has(entry.entry_id))
      .map((entry) => entry.symbol);
    const shown = symbols.slice(0, 6).join(', ');
    return symbols.length > 6
      ? t('watchlist.bulkRemoveMore', { symbols: shown, rest: symbols.length - 6 })
      : shown;
  }, [entries, selected, t]);

  const handleBulkRemoveConfirmed = () => {
    // One request per entry: the API removes by id and has no batch route.
    // Settled-count rather than Promise.all so a single failure still clears
    // the ones that worked instead of leaving the whole selection ticked.
    let outstanding = selectedVisible.length;
    if (outstanding === 0) return;
    selectedVisible.forEach((entryId) =>
      removeEntry.mutate(entryId, {
        onSettled: () => {
          outstanding -= 1;
          if (outstanding === 0) {
            setSelected(new Set());
            setBulkOpen(false);
          }
        },
      }),
    );
  };

  const columns: ReadonlyArray<Column<WatchlistEntry>> = useMemo(
    () => [
      {
        key: 'select',
        header: (
          <input
            type="checkbox"
            aria-label={t('watchlist.selectAll')}
            checked={allVisibleSelected}
            onChange={toggleAllVisible}
          />
        ),
        render: (row) => (
          <input
            type="checkbox"
            aria-label={t('watchlist.selectOne', { symbol: row.symbol })}
            checked={selected.has(row.entry_id)}
            onChange={() => toggleRow(row.entry_id)}
          />
        ),
      },
      {
        key: 'symbol',
        header: t('watchlist.colPair'),
        render: (row) => (
          <div className="watchlist__pair-cell">
            <Link
              to={`/markets?symbol=${encodeURIComponent(row.symbol)}&exchange=${encodeURIComponent(row.exchange)}`}
              className="watchlist__pair-link font-mono"
              title={t('watchlist.openChart', { symbol: row.symbol })}
            >
              {row.symbol}
              {row.exchange !== 'binance' && (
                <span className="watchlist__exchange-tag">{row.exchange}</span>
              )}
              {/* A row tracked on daily bars updates once a session. Saying so
                  is the difference between "slow by design" and "stale". */}
              {trackingIntervalOf(row) === '1d' && (
                <span className="watchlist__exchange-tag" title={t('watchlist.dailyTrackedHint')}>
                  {t('watchlist.dailyTracked')}
                </span>
              )}
            </Link>
            <WatchlistNoteCell entryId={row.entry_id} note={row.note} />
          </div>
        ),
      },
      {
        key: 'added_at',
        header: t('watchlist.colAdded'),
        render: (row) => <span className="watchlist__time">{formatTimestamp(row.added_at)}</span>,
      },
      {
        key: 'entry_price',
        header: t('watchlist.colEntryPrice'),
        align: 'right',
        render: (row) => <span className="font-mono">{formatPrice(row.entry_price)}</span>,
      },
      {
        key: 'last_price',
        header: t('watchlist.colLastPrice'),
        align: 'right',
        render: (row) => <span className="font-mono">{formatPrice(row.last_price)}</span>,
      },
      {
        key: 'current_change_pct',
        header: t('watchlist.colChange'),
        align: 'right',
        render: (row) => <PctCell pct={row.current_change_pct} />,
      },
      {
        key: 'max_gain_pct',
        header: t('watchlist.colHighMaxGain'),
        align: 'right',
        render: (row) => (
          <span className="watchlist__extreme">
            <span className="font-mono">{formatPrice(row.highest_price_since_added)}</span>
            <PctCell pct={row.max_gain_pct} />
          </span>
        ),
      },
      {
        key: 'max_drawdown_pct',
        header: t('watchlist.colLowMaxDrawdown'),
        align: 'right',
        render: (row) => (
          <span className="watchlist__extreme">
            <span className="font-mono">{formatPrice(row.lowest_price_since_added)}</span>
            <PctCell pct={row.max_drawdown_pct} />
          </span>
        ),
      },
      {
        key: 'last_price_at',
        header: t('watchlist.colUpdated'),
        render: (row) => <span className="watchlist__time">{formatTimestamp(row.last_price_at)}</span>,
      },
      {
        key: 'actions',
        header: '',
        align: 'right',
        render: (row) => (
          <span className="watchlist__actions">
            <button
              type="button"
              className="watchlist__action-btn"
              onClick={() => refreshEntry.mutate(row.entry_id)}
              disabled={refreshEntry.isPending}
              title={t('watchlist.refreshNow')}
            >
              ↻
            </button>
            <button
              type="button"
              className="watchlist__action-btn watchlist__action-btn--danger"
              onClick={() => setPendingRemove(row)}
              title={t('watchlist.removeTitle', { symbol: row.symbol })}
            >
              ✕
            </button>
          </span>
        ),
      },
    ],
    [refreshEntry, t],
  );

  return (
    <div className="watchlist-page">
      <div className="wl-tabs" role="tablist" aria-label={t('watchlist.marketLabel')}>
        {(['crypto', 'equity', 'bist'] as const).map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={market === key}
            className={market === key ? 'is-active' : ''}
            onClick={() => selectMarket(key)}
          >
            {t(`watchlist.market.${key}`)}
            <span className="wl-tabs__count">{counts[key]}</span>
          </button>
        ))}
      </div>

      <SectionHeader
        title={t('watchlist.title')}
        subtitle={t('watchlist.subtitle')}
        actions={
          <form className="watchlist__add-form" onSubmit={handleAdd}>
            <input
              type="text"
              className="watchlist__add-input font-mono"
              placeholder={PLACEHOLDER[market]}
              value={symbolInput}
              onChange={(e) => setSymbolInput(e.target.value.toUpperCase())}
              aria-label={t('watchlist.ariaPairToAdd')}
              autoComplete="off"
              spellCheck={false}
            />
            <select
              className="watchlist__add-select"
              value={exchange}
              onChange={(e) => setExchange(e.target.value)}
              aria-label={t('watchlist.ariaExchange')}
            >
              {VENUES[market].map((ex) => (
                <option key={ex} value={ex}>
                  {ex}
                </option>
              ))}
            </select>
            <button
              type="submit"
              className="watchlist__add-btn"
              disabled={addEntry.isPending || symbolInput.trim() === ''}
            >
              {addEntry.isPending ? t('watchlist.adding') : t('watchlist.addPair')}
            </button>
          </form>
        }
      />

      {addEntry.isError && (
        <div className="watchlist__error" role="alert">
          {addEntry.error instanceof Error ? addEntry.error.message : t('watchlist.failedAdd')}
        </div>
      )}
      {watchlist.isError && (
        <div className="watchlist__error" role="alert">
          {watchlist.error instanceof Error ? watchlist.error.message : t('watchlist.failedLoad')}
        </div>
      )}

      <FilterBar
        filters={[
          {
            key: 'sort',
            label: t('watchlist.sortLabel'),
            options: SORT_OPTIONS.map(({ value, label }) => ({ value, label: t(label) })),
          },
        ]}
        values={{ sort }}
        onChange={(_key, value) => setSort(parseSort(value))}
        searchPlaceholder={t('watchlist.searchPlaceholder')}
        searchValue={search}
        onSearchChange={setSearch}
      />

      {!watchlist.isLoading && entries.length === 0 && !watchlist.isError ? (
        <EmptyState
          title={search.trim() === '' ? t(`watchlist.empty.${market}`) : t('watchlist.emptyNoMatch')}
          message={
            search.trim() === ''
              ? t(`watchlist.emptyHint.${market}`)
              : t('watchlist.tryDifferent')
          }
        />
      ) : (
        <>
        {selectedVisible.length > 0 ? (
          /* Only present when something is ticked: a permanently visible
             destructive control invites the accident it warns about. */
          <div className="wl-bulk" role="region" aria-label={t('watchlist.removeSelected')}>
            <span className="wl-bulk__count">
              {t('watchlist.selectedCount', { count: selectedVisible.length })}
            </span>
            <button type="button" className="wl-bulk__clear" onClick={() => setSelected(new Set())}>
              {t('watchlist.clearSelection')}
            </button>
            <button
              type="button"
              className="wl-bulk__remove"
              onClick={() => setBulkOpen(true)}
              disabled={removeEntry.isPending}
            >
              {t('watchlist.removeSelected')}
            </button>
          </div>
        ) : null}

        <DataTable
          columns={columns}
          data={entries}
          keyExtractor={(row) => row.entry_id}
          loading={watchlist.isLoading}
          emptyMessage={t(`watchlist.empty.${market}`)}
          compact
        />
        </>
      )}

      <ConfirmDialog
        open={bulkOpen}
        title={t('watchlist.bulkRemoveTitle', { count: selectedVisible.length })}
        message={t('watchlist.bulkRemoveBody', { symbols: bulkSymbolList })}
        variant="danger"
        loading={removeEntry.isPending}
        onConfirm={handleBulkRemoveConfirmed}
        onCancel={() => setBulkOpen(false)}
      />

      <ConfirmDialog
        open={pendingRemove !== null}
        title={t('watchlist.confirmTitle')}
        message={
          pendingRemove !== null
            ? t('watchlist.confirmMessage', {
                symbol: pendingRemove.symbol,
                price: formatPrice(pendingRemove.entry_price),
              })
            : ''
        }
        variant="danger"
        confirmLabel={t('watchlist.confirmRemove')}
        loading={removeEntry.isPending}
        onConfirm={handleRemoveConfirmed}
        onCancel={() => setPendingRemove(null)}
      />
    </div>
  );
}
