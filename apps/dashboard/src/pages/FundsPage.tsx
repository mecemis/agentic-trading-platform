import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';
import { fundsApi } from '@/api/funds';
import { FundRotationModal } from '@/components/funds/analysis';
import { FUND_COLUMNS } from '@/components/funds/columns';
import { FundDaySummary } from '@/components/funds/FundDaySummary';
import { FundsSummary } from '@/components/funds/FundsSummary';
import { FundsTable, sortRows, type SortState } from '@/components/funds/FundsTable';
import { EmptyState, LoadingSpinner } from '@/components/ui';
import { useAnalysisControls } from '@/components/narrative/analysis/useAnalysisControls';
import { fmtDate } from '@/lib/format';

/** Rows rendered before the "show all" toggle. A thousand rows on open buries
 *  the point; the operator narrows with the filters, not by scrolling. */
const VISIBLE_ROWS = 60;

/**
 * Lenses over the same board. These are filters, not scores — each one answers
 * a question the operator actually asks, and none of them ranks funds by an
 * expected future return, because the measurement that would justify such a
 * column came back negative (see F-R).
 */
type Lens = 'all' | 'beatsDeposit' | 'losesToCash' | 'inflows';

const LENSES: readonly Lens[] = ['all', 'beatsDeposit', 'losesToCash', 'inflows'];

/**
 * Fund Radar — every TEFAS investment fund with what its own series measures.
 *
 * The page has one editorial commitment, and it comes from the research rather
 * than from taste: it reports what happened and never what will happen. Fund
 * return persistence was measured over five years before this page was written
 * and there is none — the long-short spread wins 38% of periods, the sign flips
 * between windows, and in equity funds last quarter's winners actively
 * underperform. So there is no "will appreciate" column, past returns are
 * labelled as history, and the columns that carry real information are the ones
 * that say what a return was measured against.
 */
export function FundsPage() {
  const { t } = useTranslation('funds');
  const [searchParams, setSearchParams] = useSearchParams();
  const kategori = searchParams.get('kategori');
  const lens = (searchParams.get('lens') as Lens | null) ?? 'all';
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<SortState>({ key: null, direction: 'desc' });
  const [showAll, setShowAll] = useState(false);
  const [rotationOpen, setRotationOpen] = useState(false);
  const controls = useAnalysisControls();

  const radar = useQuery({
    queryKey: ['funds-radar', kategori],
    queryFn: () => fundsApi.radar(kategori),
    // TEFAS publishes one NAV a day; the ingest cycle runs every few hours.
    staleTime: 30 * 60_000,
    retry: false,
  });

  const benchmarks = useQuery({
    queryKey: ['funds-benchmarks'],
    queryFn: fundsApi.benchmarks,
    staleTime: 30 * 60_000,
    retry: false,
  });

  const categories = useMemo(() => {
    const seen = new Set<string>();
    for (const row of radar.data?.funds ?? []) {
      if (row.kategori) seen.add(row.kategori);
    }
    return [...seen].sort((a, b) => a.localeCompare(b, 'tr'));
  }, [radar.data]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleUpperCase('tr');
    return (radar.data?.funds ?? []).filter((row) => {
      if (needle) {
        const haystack = `${row.fon_kodu} ${row.fon_unvan ?? ''} ${row.kurucu_unvan ?? ''}`.toLocaleUpperCase('tr');
        if (!haystack.includes(needle)) return false;
      }
      switch (lens) {
        case 'beatsDeposit':
          // Strictly greater, and only where the comparison exists — a fund
          // with no one-year figure has not beaten anything.
          return row.mevduat_farki_1y !== null && row.mevduat_farki_1y > 0;
        case 'losesToCash':
          return row.trend === 'yukari' && row.trend_nakit === 'asagi';
        case 'inflows':
          return row.net_akis_1a !== null && row.net_akis_1a > 0;
        default:
          return true;
      }
    });
  }, [radar.data, query, lens]);

  const ordered = useMemo(() => sortRows(filtered, sort, FUND_COLUMNS), [filtered, sort]);

  // Its own query rather than derived from the radar rows: the day view counts
  // the whole traded universe, while the radar is filtered and paged.
  const day = useQuery({
    queryKey: ['fund-day'],
    queryFn: fundsApi.day,
    staleTime: 10 * 60_000,
    retry: false,
  });
  const visible = showAll ? ordered : ordered.slice(0, VISIBLE_ROWS);

  const setParam = (key: string, value: string | null) => {
    setShowAll(false);
    setSearchParams(
      (params) => {
        const copy = new URLSearchParams(params);
        if (value === null) copy.delete(key);
        else copy.set(key, value);
        return copy;
      },
      { replace: true },
    );
  };

  const handleSort = (key: string) => {
    setSort((current) =>
      current.key === key
        ? { key, direction: current.direction === 'desc' ? 'asc' : 'desc' }
        : { key, direction: 'desc' },
    );
  };

  const newest = radar.data?.funds.find((row) => row.son_seans)?.son_seans ?? null;

  return (
    <section className="page" aria-labelledby="funds-heading">
      <header className="page__head">
        <h1 id="funds-heading">{t('title')}</h1>
        <p className="text-muted">{t('subtitle')}</p>
      </header>

      {/* Stated once, prominently, and sourced: this is a record of what
          happened, and the measurement says it does not predict what will. */}
      <p className="callout callout--warn">{t('notAForecast')}</p>

      {radar.isLoading && <LoadingSpinner />}
      {radar.isError && <EmptyState title={t('error.title')} message={(radar.error as Error).message} />}

      {radar.data && (
        <>
          <FundsSummary rows={radar.data.funds} benchmarks={benchmarks.data?.benchmarks ?? []} />

          <div className="funds-toolbar">
            <label className="funds-toolbar__field">
              <span className="text-muted">{t('filter.category')}</span>
              <select value={kategori ?? ''} onChange={(e) => setParam('kategori', e.target.value || null)}>
                <option value="">{t('filter.allCategories')}</option>
                {categories.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>

            <label className="funds-toolbar__field">
              <span className="text-muted">{t('filter.search')}</span>
              <input
                type="search"
                value={query}
                placeholder={t('filter.searchPlaceholder')}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>

            <div className="funds-lenses" role="group" aria-label={t('filter.lens')}>
              {LENSES.map((option) => (
                <button
                  key={option}
                  type="button"
                  className={`funds-lens${lens === option ? ' funds-lens--active' : ''}`}
                  onClick={() => setParam('lens', option === 'all' ? null : option)}
                  title={t(`lens.${option}Hint`)}
                >
                  {t(`lens.${option}`)}
                </button>
              ))}
            </div>

            <button type="button" className="funds-lens funds-ai" onClick={() => setRotationOpen(true)}>
              {t('ai.openRotation')}
            </button>

            {sort.key !== null && (
              <button type="button" className="funds-reset-sort" onClick={() => setSort({ key: null, direction: 'desc' })}>
                {t('sort.reset')}
              </button>
            )}
          </div>

          {rotationOpen && (
            <FundRotationModal
              backends={controls.backends}
              backend={controls.backend}
              onBackendChange={controls.setBackend}
              onClose={() => setRotationOpen(false)}
            />
          )}

          <p className="text-muted funds-coverage">
            {t('coverage', {
              shown: visible.length,
              matched: ordered.length,
              total: radar.data.count,
              measured: radar.data.measured,
            })}
            {newest ? ` · ${t('asOf', { date: fmtDate(newest) })}` : ''}
          </p>

          {/* Above the table: "what happened today" is the question an operator
              opens this page with, and every column below it trails a month. */}
          {day.data && <FundDaySummary day={day.data} />}

          {ordered.length === 0 ? (
            <EmptyState title={t('empty.title')} message={t('empty.description')} />
          ) : (
            <>
              <div className="funds-table-wrap">
                <FundsTable rows={visible} columns={FUND_COLUMNS} context={{ t }} sort={sort} onSort={handleSort} />
              </div>
              {!showAll && ordered.length > visible.length && (
                <button type="button" className="funds-show-all" onClick={() => setShowAll(true)}>
                  {t('showAll', { count: ordered.length })}
                </button>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}
