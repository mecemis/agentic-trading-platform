import { useCallback, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';
import { SqueezeBatchModal } from '@/components/squeeze/SqueezeBatchModal';
import { SqueezeDrawer } from '@/components/squeeze/SqueezeDrawer';
import { SqueezeTable, sortRows, type SortState } from '@/components/squeeze/SqueezeTable';
import { SqueezeTradeDock } from '@/components/squeeze/SqueezeTradeDock';
import { columnsFor } from '@/components/squeeze/columns';
import { useSqueezeList } from '@/hooks/useSqueeze';
import { fmtDateTime } from '@/lib/format';
import { readVerdicts, writeVerdicts } from '@/lib/squeezeVerdicts';
import { MARKET_EXCHANGE, type SqueezeDirection, type SqueezeMarket } from '@/types/squeeze';
import type { SqueezeAssessment } from '@/types/squeezeAnalysis';

//: Hard cap on one comparative AI read, matching llm-research-svc's own
//: MAX_BATCH_SYMBOLS. Beyond it the prompt stops fitting a small model's usable
//: context and the comparison degrades into a list.
const MAX_SELECTION = 12;

//: Crypto has both sides; US equities have only one that can be evidenced. There
//: is no per-symbol feed for long crowding in equities (no open interest, no
//: margin balances), so a "long flush" tab there would be mirrored arithmetic
//: over data that does not exist.
const DIRECTIONS: Record<SqueezeMarket, readonly SqueezeDirection[]> = {
  crypto: ['short', 'long'],
  equity: ['short'],
};

export function SqueezePage() {
  const { t } = useTranslation('squeeze');
  const [searchParams, setSearchParams] = useSearchParams();

  const market: SqueezeMarket = searchParams.get('market') === 'equity' ? 'equity' : 'crypto';
  const requestedDirection: SqueezeDirection = searchParams.get('direction') === 'long' ? 'long' : 'short';
  const direction = DIRECTIONS[market].includes(requestedDirection) ? requestedDirection : 'short';
  const exchange = MARKET_EXCHANGE[market];

  const [openSymbol, setOpenSymbol] = useState<string | null>(null);
  // Which row's levels are staged in the order form. Separate from `openSymbol`
  // on purpose: the evidence drawer and the order form answer different
  // questions, and closing one should not close the other.
  const [stagedSymbol, setStagedSymbol] = useState<string | null>(null);
  const [batchOpen, setBatchOpen] = useState(false);
  const [sort, setSort] = useState<SortState>({ key: null, direction: 'desc' });
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [verdicts, setVerdicts] = useState(() => readVerdicts(market, direction));

  const { data, isLoading, isError } = useSqueezeList(direction, exchange);
  const columns = useMemo(() => columnsFor(market), [market]);

  const context = useMemo(
    () => ({ direction, baseRate: data?.base_rates?.['24'] ?? null, verdicts, t }),
    [direction, data, verdicts, t],
  );

  // The service returns rows in ITS ranking order (evidence score descending),
  // which stays the default: it is the scan's own answer, and re-deriving an
  // order client-side would quietly disagree the moment the definitions drift.
  const rows = useMemo(
    () => sortRows(data?.results ?? [], sort, columns, context),
    [data, sort, columns, context],
  );

  const selectedSymbols = useMemo(
    () => rows.filter((r) => selected.has(r.symbol)).map((r) => r.symbol),
    [rows, selected],
  );

  const switchScan = (next: { market?: SqueezeMarket; direction?: SqueezeDirection }) => {
    const nextMarket = next.market ?? market;
    const nextDirection = next.direction ?? (DIRECTIONS[nextMarket].includes(direction) ? direction : 'short');
    setOpenSymbol(null);
    // Selection and sort are per scan: carrying a crypto selection into the
    // equity tab would arm the AI button with symbols that are not on screen.
    setSelected(new Set());
    setSort({ key: null, direction: 'desc' });
    setVerdicts(readVerdicts(nextMarket, nextDirection));
    setSearchParams(
      (params) => {
        const copy = new URLSearchParams(params);
        if (nextMarket === 'equity') copy.set('market', 'equity');
        else copy.delete('market');
        if (nextDirection === 'long') copy.set('direction', 'long');
        else copy.delete('direction');
        return copy;
      },
      { replace: true },
    );
  };

  /** Click a header: descending first (interesting values are large), then
   *  ascending, then back to the scan's own ranking. */
  const handleSort = (key: string) => {
    setSort((current) => {
      if (current.key !== key) return { key, direction: 'desc' };
      if (current.direction === 'desc') return { key, direction: 'asc' };
      return { key: null, direction: 'desc' };
    });
  };

  const toggleSelect = (symbol: string) => {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(symbol)) next.delete(symbol);
      else if (next.size < MAX_SELECTION) next.add(symbol);
      return next;
    });
  };

  const toggleSelectVisible = () => {
    setSelected((current) => {
      if (rows.every((r) => current.has(r.symbol)) && rows.length > 0) return new Set();
      // Fills up to the cap in the table's CURRENT order, so "select all" after
      // sorting by probability takes the top twelve by probability.
      return new Set(rows.slice(0, MAX_SELECTION).map((r) => r.symbol));
    });
  };

  const handleVerdicts = useCallback(
    (incoming: Record<string, SqueezeAssessment>) => {
      setVerdicts(writeVerdicts(market, direction, incoming));
    },
    [market, direction],
  );

  return (
    <section className="page" aria-labelledby="squeeze-heading">
      <header className="page__head">
        <h1 id="squeeze-heading">{t('title')}</h1>
        <p className="text-muted">{t(`subtitle.${market}`)}</p>
      </header>

      {/* Stated once, prominently, and not as fine print: prior research killed
          the tradable version of this idea, and the surface must never be read
          as a trade signal. */}
      <p className="callout callout--warn">{t('notTradingSignal')}</p>

      <div className="squeeze-tabs" role="tablist" aria-label={t('market.label')}>
        {(['crypto', 'equity'] as const).map((m) => (
          <button
            key={m}
            type="button"
            role="tab"
            aria-selected={market === m}
            className={market === m ? 'is-active' : ''}
            onClick={() => switchScan({ market: m })}
          >
            {t(`market.${m}`)}
          </button>
        ))}
      </div>

      <div className="squeeze-toolbar">
        <div className="squeeze-toggle" role="group" aria-label={t('title')}>
          {DIRECTIONS[market].map((d) => (
            <button
              key={d}
              type="button"
              aria-pressed={direction === d}
              className={direction === d ? 'is-active' : ''}
              onClick={() => switchScan({ direction: d })}
              title={t(`direction.${d}Hint`)}
            >
              {t(`direction.${d}`)}
            </button>
          ))}
          {market === 'equity' && (
            <span className="text-muted squeeze-hint squeeze-toggle__note" title={t('direction.equityLongWhy')}>
              {t('direction.equityLongUnavailable')}
            </span>
          )}
        </div>

        {sort.key !== null && (
          <button type="button" className="squeeze-reset-sort" onClick={() => setSort({ key: null, direction: 'desc' })}>
            {t('sort.reset')}
          </button>
        )}

        {/* Manual trigger only, like every other analysis on the platform —
            and this is the most expensive call on the page. */}
        <button
          type="button"
          className="squeeze-batch-btn"
          disabled={selectedSymbols.length === 0}
          title={selectedSymbols.length === 0 ? t('batch.emptyHint') : t('batch.hint', { max: MAX_SELECTION })}
          onClick={() => setBatchOpen(true)}
        >
          {t('batch.button', { count: selectedSymbols.length })}
        </button>
      </div>

      {batchOpen && selectedSymbols.length > 0 && (
        <SqueezeBatchModal
          symbols={selectedSymbols}
          direction={direction}
          exchange={exchange}
          onVerdicts={handleVerdicts}
          onClose={() => setBatchOpen(false)}
        />
      )}

      {data?.horizons && (
        <details className="squeeze-explainer">
          <summary>{t('horizonsExplainer')}</summary>
          <ul>
            {Object.entries(data.horizons).map(([hours, text]) => (
              <li key={hours}>{text}</li>
            ))}
          </ul>
        </details>
      )}

      <div className="squeeze-layout">
        <div className="squeeze-table-wrap">
          {isLoading && <p>{t('table.loading')}</p>}
          {isError && <p className="text-red">{t('table.error')}</p>}

          {data && rows.length === 0 && (
            <div className="empty-state">
              <p>{t('table.empty')}</p>
              <p className="text-muted">{t(`table.emptyHint.${market}`)}</p>
            </div>
          )}

          {data && rows.length > 0 && (
            <SqueezeTable
              rows={rows}
              columns={columns}
              context={context}
              sort={sort}
              onSort={handleSort}
              selected={selected}
              onToggleSelect={toggleSelect}
              onToggleSelectVisible={toggleSelectVisible}
              selectionFull={selected.size >= MAX_SELECTION}
              openSymbol={openSymbol}
              onOpenSymbol={setOpenSymbol}
              exchange={exchange}
              onStageTrade={setStagedSymbol}
              // The manual order path attaches protection only to a BUY, and a
              // long flush pays going down — so its plan has no order to stage.
              stagingDisabled={direction === 'long'}
            />
          )}

          {data && (
            <p className="text-muted squeeze-hint">
              {t('table.snapshot')}: {fmtDateTime(data.generated_at)}
            </p>
          )}

          {/* Under the table rather than beside it: the form is wider than a
              sidebar column, and it is read after a row has been chosen. */}
          {stagedSymbol && (
            <SqueezeTradeDock
              symbol={stagedSymbol}
              direction={direction}
              exchange={exchange}
              onClose={() => setStagedSymbol(null)}
            />
          )}
        </div>

        {openSymbol && (
          <SqueezeDrawer
            symbol={openSymbol}
            direction={direction}
            exchange={exchange}
            onVerdicts={handleVerdicts}
            onClose={() => setOpenSymbol(null)}
          />
        )}
      </div>
    </section>
  );
}
