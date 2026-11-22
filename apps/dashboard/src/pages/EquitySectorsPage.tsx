import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';
import { equitySectorsApi } from '@/api/equitySectors';
import { CompanyTable } from '@/components/equity/CompanyTable';
import { SectorBoardTable } from '@/components/equity/SectorBoardTable';
import { SectorCompaniesModal, SectorOutlookModal } from '@/components/equity/analysis';
import { EmptyState, LoadingSpinner, SectionHeader } from '@/components/ui';
import { useAnalysisControls } from '@/components/narrative/analysis/useAnalysisControls';
import { fmtDateTime } from '@/lib/format';

//: Members shown before the "show all" toggle. The stored view holds 75 per
//: sector; a page that opens with all of them buries the leadership it exists
//: to surface.
const VISIBLE_COMPANIES = 20;

/**
 * US-equity sector intelligence.
 *
 * Two levels, one question: which slices of the market are gaining, and inside
 * the ones that are, which companies are actually leading their peers. The
 * measured board answers the first half; the AI reads answer the forward-looking
 * half and are required to reason against the board rather than restate it.
 */
export function EquitySectorsPage() {
  const { t } = useTranslation('equity');
  const [searchParams, setSearchParams] = useSearchParams();
  const selected = searchParams.get('sector');
  const [showAll, setShowAll] = useState(false);
  const [outlookOpen, setOutlookOpen] = useState(false);
  const [companiesOpen, setCompaniesOpen] = useState(false);
  const controls = useAnalysisControls();

  const board = useQuery({
    queryKey: ['equity-sectors'],
    queryFn: equitySectorsApi.board,
    // The daily cycle re-renders every few hours; polling faster is wasted work.
    staleTime: 10 * 60_000,
    retry: false,
  });

  const selectedSector = useMemo(
    () => board.data?.sectors.find((s) => s.key === selected) ?? null,
    [board.data, selected],
  );

  const companies = useQuery({
    queryKey: ['equity-sector-companies', selected],
    queryFn: () => equitySectorsApi.companies(selected as string),
    // Gated on the row's own member count rather than on theme-ness. Most
    // themes DO have a company population (Software, Biotech, Semiconductors,
    // Aerospace & Defence, drawn from the screener's industry labels); the
    // three that do not are concepts, and the endpoint refuses those with 422 —
    // firing the request anyway would turn every such click into a logged
    // rejection.
    enabled: Boolean(selected) && (selectedSector?.members ?? 0) > 0,
    staleTime: 10 * 60_000,
    retry: false,
  });

  const selectSector = (key: string) => {
    setShowAll(false);
    setSearchParams(
      (params) => {
        const copy = new URLSearchParams(params);
        // A theme has no member population, so it opens nothing — the board row
        // still shows its rotation, which is all a theme can honestly offer.
        copy.set('sector', key);
        return copy;
      },
      { replace: true },
    );
  };

  return (
    <section className="page" aria-labelledby="equity-sectors-heading">
      <header className="page__head">
        <h1 id="equity-sectors-heading">{t('title')}</h1>
        <p className="text-muted">{t('subtitle')}</p>
      </header>

      {/* Stated once, prominently: this is research, and the AI half of it is a
          judgement rather than a measurement. */}
      <p className="callout callout--warn">{t('notAdvice')}</p>

      <div className="eq-toolbar">
        {board.data && (
          <span className="text-muted eq-toolbar__coverage">
            {t('coverage', {
              symbols: board.data.coverage.symbols,
              session: board.data.coverage.newest_session ?? '—',
              benchmark: board.data.benchmark,
            })}
            {' · '}
            {fmtDateTime(board.data.snapshot_at)}
          </span>
        )}
        <button
          type="button"
          className="eq-analyze-btn"
          disabled={!board.data || !controls.aiAvailable}
          title={controls.aiAvailable ? t('analysis.outlookHint') : t('analysis.unavailable')}
          onClick={() => setOutlookOpen(true)}
        >
          {t('analysis.outlookButton')}
        </button>
      </div>

      {outlookOpen && (
        <SectorOutlookModal
          backends={controls.backends}
          backend={controls.backend}
          onBackendChange={controls.setBackend}
          onClose={() => setOutlookOpen(false)}
        />
      )}

      {board.isLoading && <LoadingSpinner />}
      {board.isError && (
        <EmptyState
          title={t('board.unavailable')}
          message={t('board.unavailableHint')}
        />
      )}

      {board.data && (
        <>
          <SectionHeader title={t('board.title')} subtitle={t('board.subtitle', { benchmark: board.data.benchmark })} />
          <div className="eq-board-wrap">
            <SectorBoardTable sectors={board.data.sectors} selected={selected} onSelect={selectSector} />
          </div>
        </>
      )}

      {selected && selectedSector && (
        <section className="eq-drill">
          <SectionHeader
            title={t('companies.title', { sector: selectedSector.label })}
            subtitle={
              selectedSector.members === 0
                ? t('companies.themeSubtitle')
                : selectedSector.is_theme
                  ? t('companies.themeIndustrySubtitle')
                  : t('companies.subtitle', { sector: selectedSector.label })
            }
          />

          {selectedSector.members === 0 ? (
            <EmptyState title={t('companies.themeTitle')} message={t('companies.themeHint')} />
          ) : (
            <>
              <div className="eq-toolbar">
                {companies.data && (
                  <span className="text-muted">
                    {t('companies.count', { count: companies.data.count })}
                  </span>
                )}
                <button
                  type="button"
                  className="eq-analyze-btn"
                  disabled={!companies.data?.count || !controls.aiAvailable}
                  title={controls.aiAvailable ? t('analysis.companiesHint') : t('analysis.unavailable')}
                  onClick={() => setCompaniesOpen(true)}
                >
                  {t('analysis.companiesButton', { sector: selectedSector.label })}
                </button>
              </div>

              {companiesOpen && (
                <SectorCompaniesModal
                  sectorKey={selectedSector.key}
                  sectorLabel={selectedSector.label}
                  backends={controls.backends}
                  backend={controls.backend}
                  onBackendChange={controls.setBackend}
                  onClose={() => setCompaniesOpen(false)}
                />
              )}

              {companies.isLoading && <LoadingSpinner />}
              {companies.isError && (
                <EmptyState title={t('companies.unavailable')} message={t('companies.unavailableHint')} />
              )}
              {companies.data && (
                <>
                  <div className="eq-board-wrap">
                    <CompanyTable
                      companies={companies.data.companies}
                      limit={showAll ? companies.data.companies.length : VISIBLE_COMPANIES}
                    />
                  </div>
                  {companies.data.companies.length > VISIBLE_COMPANIES && (
                    <button type="button" className="eq-more-btn" onClick={() => setShowAll((value) => !value)}>
                      {showAll
                        ? t('companies.showFewer')
                        : t('companies.showAll', { count: companies.data.companies.length })}
                    </button>
                  )}
                </>
              )}
            </>
          )}
        </section>
      )}
    </section>
  );
}
