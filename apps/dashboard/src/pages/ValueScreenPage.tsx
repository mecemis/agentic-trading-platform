import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';
import { valueScreenApi } from '@/api/valueScreen';
import { BaseRates } from '@/components/value/BaseRates';
import { RegimeBanner } from '@/components/value/RegimeBanner';
import { ValueAnalysisModal } from '@/components/value/ValueAnalysisModal';
import { ValueTable } from '@/components/value/ValueTable';
import { VALUE_COLUMNS } from '@/components/value/columns';
import { EmptyState, LoadingSpinner } from '@/components/ui';
import { sortRows, type SortState } from '@/components/table/sorting';
import type { ValueMarket, ValueScoreRow, ValueVerdict } from '@/types/valueScreen';
import './ValueScreenPage.css';

/** Rows drawn before the operator asks for the rest. The US screen ranks a few
 *  thousand names and most people read the top of it. */
const PAGE = 60;

const MARKETS: readonly ValueMarket[] = ['bist', 'us'];
const VERDICTS: readonly ValueVerdict[] = ['undervalued', 'neutral'];

/**
 * The value screen.
 *
 * Two things this page states rather than leaves to be discovered, because both
 * change what the numbers mean.
 *
 * **A dash is not a zero.** A block with too few factors has no score. Printing
 * 0.00 would say the company is exactly average on something nobody measured,
 * and in a four-factor block that assertion moves the score by a quarter of a
 * standard deviation.
 *
 * **Cheap is not undervalued.** The verdict needs the price, the balance sheet
 * and the business quality to agree; the cheapest decile of any market is full
 * of companies that are cheap because they are failing. The hint says so above
 * the table rather than in a tooltip nobody opens.
 *
 * **An implied upside is not an expected return.** "If it re-rated" is
 * arithmetic on today's multiples; a company can trade below its peers for
 * years. The measured base rates sit above the table so the two are read
 * together, and the page says which of them was measured.
 */
export function ValueScreenPage() {
  const { t } = useTranslation('value');
  const [searchParams, setSearchParams] = useSearchParams();
  const [sort, setSort] = useState<SortState>({ key: null, direction: 'desc' });
  const [showAll, setShowAll] = useState(false);
  const [analyzing, setAnalyzing] = useState<ValueScoreRow | null>(null);
  const [backend, setBackend] = useState<string | undefined>(undefined);

  const market = (searchParams.get('market') as ValueMarket | null) ?? 'bist';
  const query = searchParams.get('q') ?? '';
  const verdict = searchParams.get('verdict') ?? '';
  const includeExcluded = searchParams.get('excluded') === '1';

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value) next.set(key, value);
    else next.delete(key);
    setSearchParams(next, { replace: true });
  };

  const screen = useQuery({
    queryKey: ['value-screen', market, includeExcluded],
    queryFn: () => valueScreenApi.screen(market, { includeExcluded }),
  });
  const regime = useQuery({ queryKey: ['market-regime'], queryFn: valueScreenApi.regime });
  const backends = useQuery({ queryKey: ['value-analysis-backends'], queryFn: valueScreenApi.backends });

  const rows = useMemo(() => {
    const all = screen.data?.companies ?? [];
    const needle = query.trim().toLowerCase();
    const filtered = all.filter((row) => {
      if (verdict && row.verdict !== verdict) return false;
      if (!needle) return true;
      return (
        row.symbol.toLowerCase().includes(needle) ||
        (row.name ?? '').toLowerCase().includes(needle) ||
        (row.sector ?? '').toLowerCase().includes(needle)
      );
    });
    return sortRows(filtered, sort, VALUE_COLUMNS);
  }, [screen.data, query, verdict, sort]);

  const shown = showAll ? rows : rows.slice(0, PAGE);
  const undervalued = (screen.data?.companies ?? []).filter((row) => row.verdict === 'undervalued').length;
  const currentRegime = regime.data?.markets.find((row) => row.market === market);

  const toggleSort = (key: string) =>
    setSort((prev) =>
      prev.key === key
        ? { key, direction: prev.direction === 'desc' ? 'asc' : 'desc' }
        : { key, direction: 'desc' },
    );

  return (
    <div className="value-page">
      <header className="value-page__header">
        <h1>{t('title')}</h1>
        <p className="value-page__subtitle">{t('subtitle')}</p>
      </header>

      <nav className="value-page__markets" aria-label={t('title')}>
        {MARKETS.map((key) => (
          <button
            key={key}
            type="button"
            className={`value-tab ${key === market ? 'is-active' : ''}`}
            onClick={() => setParam('market', key)}
          >
            {t(`markets.${key}`)}
          </button>
        ))}
      </nav>

      <RegimeBanner regime={currentRegime} />

      <p className="value-page__hint">{t('verdictHint')}</p>
      <p className="value-page__hint">{t('readHint')}</p>

      <BaseRates rates={screen.data?.base_rates ?? []} />

      <div className="value-page__filters">
        <input
          type="search"
          className="value-search"
          value={query}
          placeholder={t('filters.searchPlaceholder')}
          aria-label={t('filters.search')}
          onChange={(event) => setParam('q', event.target.value)}
        />
        <select
          className="value-select"
          value={verdict}
          aria-label={t('filters.verdict')}
          onChange={(event) => setParam('verdict', event.target.value)}
        >
          <option value="">{t('filters.all')}</option>
          {VERDICTS.map((key) => (
            <option key={key} value={key}>
              {t(`verdicts.${key}`)}
            </option>
          ))}
        </select>
        <label className="value-checkbox">
          <input
            type="checkbox"
            checked={includeExcluded}
            onChange={(event) => setParam('excluded', event.target.checked ? '1' : '')}
          />
          {t('filters.includeExcluded')}
        </label>
      </div>

      {screen.isLoading ? <LoadingSpinner /> : null}

      {screen.isError ? <EmptyState title={t('error')} message={String(screen.error)} /> : null}

      {screen.data && screen.data.as_of === null ? (
        <EmptyState title={t('title')} message={t('notRun')} />
      ) : null}

      {screen.data && screen.data.as_of !== null ? (
        <>
          <p className="value-page__meta">
            {t('asOf', { date: screen.data.as_of })} ·{' '}
            {t('coverage', { shown: shown.length, count: screen.data.count, undervalued })} · {t('nullHint')}
          </p>

          {rows.length === 0 ? (
            <EmptyState title={t('empty.title')} message={t('empty.description')} />
          ) : (
            <div className="value-table-wrap">
              <ValueTable
                market={market}
                rows={shown}
                columns={VALUE_COLUMNS}
                sort={sort}
                onSort={toggleSort}
                onAnalyze={setAnalyzing}
              />
            </div>
          )}

          {!showAll && rows.length > PAGE ? (
            <button type="button" className="value-show-all" onClick={() => setShowAll(true)}>
              {rows.length}
            </button>
          ) : null}
        </>
      ) : null}

      {analyzing ? (
        <ValueAnalysisModal
          market={market}
          symbol={analyzing.symbol}
          backends={backends.data}
          backend={backend}
          onBackendChange={setBackend}
          onClose={() => setAnalyzing(null)}
        />
      ) : null}
    </div>
  );
}
