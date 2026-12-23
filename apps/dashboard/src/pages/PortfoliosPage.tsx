import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { narrativeApi } from '@/api/narrative';
import type { PortfolioView } from '@/types/narrative';
import { EmptyState, LoadingSpinner, SectionHeader } from '@/components/ui';
import { TIER_COLOR } from '@/lib/narrativeFormat';
import { PortfolioAnalysisModal } from '@/components/narrative/analysis/modals';
import { useAnalysisControls } from '@/components/narrative/analysis/useAnalysisControls';
import { fmtDateTime } from '@/lib/format';
import { IngestStatusNote } from '@/components/narrative/IngestStatusNote';

const ORDER = ['conservative', 'balanced', 'aggressive'];

type PortfolioModalState = { readonly mode: 'portfolios' } | { readonly mode: 'template'; readonly template: string };

function PortfolioCard({
  name,
  p,
  aiAvailable,
  onAnalyze,
}: {
  readonly name: string;
  readonly p: PortfolioView;
  readonly aiAvailable: boolean;
  readonly onAnalyze: () => void;
}) {
  const { t } = useTranslation('narrative');
  const maxWeight = Math.max(0.01, ...p.positions.map((x) => x.weight));
  return (
    <div className="nrv-port">
      <div className="nrv-port__head">
        <span className="nrv-port__name">{name}</span>
        <span className="nrv-port__meta">
          {t('portfolios.meta', { invested: (p.invested * 100).toFixed(0), n: p.positions.length })}
        </span>
        <button
          className="nrv-an__cell-btn"
          disabled={!aiAvailable}
          title={aiAvailable ? t('portfolios.cellTitle') : t('shared.aiUnavailable')}
          onClick={onAnalyze}
        >
          AI
        </button>
      </div>
      {p.positions.map((pos) => {
        const color =
          pos.kind === 'core' ? 'var(--color-primary)' : (TIER_COLOR[pos.risk_tier ?? ''] ?? 'var(--text-muted)');
        return (
          <div key={pos.token_id} className={`nrv-pos${pos.kind === 'core' ? ' nrv-pos--core' : ''}`}>
            <span className="nrv-pos__sym">{pos.symbol ?? pos.token_id}</span>
            <div className="nrv-pos__bar">
              <div className="nrv-bar">
                <div
                  className="nrv-bar__fill"
                  style={{ width: `${(pos.weight / maxWeight) * 100}%`, background: color }}
                />
              </div>
            </div>
            <span className="nrv-pos__wt">{(pos.weight * 100).toFixed(1)}%</span>
          </div>
        );
      })}
    </div>
  );
}

export function PortfoliosPage() {
  const { t } = useTranslation('narrative');
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['narrative-portfolios'],
    queryFn: narrativeApi.getPortfolios,
  });
  const { backends, aiAvailable, backend, setBackend } = useAnalysisControls();
  const [modal, setModal] = useState<PortfolioModalState | null>(null);

  if (isLoading) {
    return (
      <div className="page-grid">
        <SectionHeader title={t('portfolios.title')} subtitle={t('shared.loading')} />
        <LoadingSpinner />
      </div>
    );
  }
  if (isError || data == null) {
    return (
      <div className="page-grid">
        <SectionHeader title={t('portfolios.title')} />
        <EmptyState title={t('shared.unreachable')} message={String((error as Error)?.message ?? '')} />
      </div>
    );
  }

  return (
    <div className="page-grid">
      <SectionHeader
        title={t('portfolios.title')}
        subtitle={t('portfolios.subtitle', { asOf: t('shared.asOf', { time: fmtDateTime(data.generated_at) }) })}
        actions={
          <div className="nrv-an__actions">
            <button
              className="nrv-an__bulk-btn"
              disabled={!aiAvailable}
              title={aiAvailable ? t('portfolios.bulkTitle') : t('shared.aiUnavailable')}
              onClick={() => setModal({ mode: 'portfolios' })}
            >
              {t('portfolios.bulkBtn')}
            </button>
            <span className="nrv-advisory">{t('shared.advisoryNfa')}</span>
          </div>
        }
      />
      <IngestStatusNote />
      <div className="nrv-portfolios">
        {ORDER.map((name) => {
          const p = data.portfolios[name];
          return p == null ? null : (
            <PortfolioCard
              key={name}
              name={name}
              p={p}
              aiAvailable={aiAvailable}
              onAnalyze={() => setModal({ mode: 'template', template: name })}
            />
          );
        })}
      </div>

      {modal !== null && (
        <PortfolioAnalysisModal
          {...(modal.mode === 'template' ? { mode: 'template', template: modal.template } : { mode: 'portfolios' })}
          backends={backends}
          backend={backend}
          onBackendChange={setBackend}
          onClose={() => setModal(null)}
        />
      )}
    </div>
  );
}
