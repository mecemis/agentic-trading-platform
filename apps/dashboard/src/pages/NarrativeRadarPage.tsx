import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { narrativeApi } from '@/api/narrative';
import type { NarrativeRow } from '@/types/narrative';
import { DataTable, EmptyState, LoadingSpinner, MetricCard, SectionHeader, StatusBadge } from '@/components/ui';
import type { Column } from '@/components/ui';
import { fmtPct, fmtUsd, LIFECYCLE_COLOR, LIFECYCLE_ORDER, LIFECYCLE_STATUS, pnlClass } from '@/lib/narrativeFormat';
import { RadarAnalysisModal } from '@/components/narrative/analysis/modals';
import { useAnalysisControls } from '@/components/narrative/analysis/useAnalysisControls';
import { fmtDateTime } from '@/lib/format';
import { IngestStatusNote } from '@/components/narrative/IngestStatusNote';

/** Hundreds of narratives come back; the table shows them in pages of this many. */
const NARRATIVE_PAGE_SIZE = 50;

type RadarModalState =
  | { readonly mode: 'radar' }
  | { readonly mode: 'narrative'; readonly narrativeId: string; readonly name: string | null };

function Meter({ value, color }: { readonly value: number; readonly color: string }) {
  const pct = Math.max(0, Math.min(1, value)) * 100;
  return (
    <div className="nrv-meter">
      <div className="nrv-bar">
        <div className="nrv-bar__fill" style={{ width: `${pct}%`, background: color }} />
      </div>
      <span className="nrv-meter__val">{(value * 100).toFixed(0)}</span>
    </div>
  );
}

function StageBar({ counts, total }: { readonly counts: Record<string, number>; readonly total: number }) {
  if (total === 0) return null;
  return (
    <div className="nrv-stagebar">
      {LIFECYCLE_ORDER.map((stage) => {
        const n = counts[stage] ?? 0;
        if (n === 0) return null;
        return (
          <div
            key={stage}
            className="nrv-stagebar__seg"
            style={{ flex: n, background: LIFECYCLE_COLOR[stage] }}
            title={`${stage}: ${n}`}
          >
            {n / total > 0.06 ? `${stage} ${n}` : ''}
          </div>
        );
      })}
    </div>
  );
}

export function NarrativeRadarPage() {
  const { t } = useTranslation('narrative');
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['narrative-radar'],
    queryFn: narrativeApi.getRadar,
  });
  const { backends, aiAvailable, backend, setBackend } = useAnalysisControls();
  const [modal, setModal] = useState<RadarModalState | null>(null);

  const columns = useMemo<Array<Column<NarrativeRow>>>(
    () => [
      {
        key: 'name',
        header: t('radar.colNarrative'),
        sortable: true,
        render: (r) => <span className="nrv-sym">{r.name ?? r.id}</span>,
      },
      {
        key: 'lifecycle',
        header: t('radar.colStage'),
        sortable: true,
        render: (r) => <StatusBadge status={LIFECYCLE_STATUS[r.lifecycle] ?? 'unknown'} term={r.lifecycle} size="sm" />,
      },
      {
        key: 'strength',
        header: t('radar.colStrength'),
        align: 'right',
        sortable: true,
        render: (r) => <Meter value={r.strength} color={LIFECYCLE_COLOR[r.lifecycle] ?? 'var(--text-muted)'} />,
      },
      {
        key: 'momentum',
        header: t('radar.colMom24h'),
        align: 'right',
        sortable: true,
        render: (r) => <span className={`${pnlClass(r.momentum)} nrv-num`}>{fmtPct(r.momentum)}</span>,
      },
      {
        key: 'acceleration',
        header: t('radar.colAccel'),
        align: 'right',
        sortable: true,
        render: (r) => <span className={`${pnlClass(r.acceleration)} nrv-num`}>{fmtPct(r.acceleration)}</span>,
      },
      {
        key: 'tvl',
        header: t('radar.colTvl'),
        align: 'right',
        sortable: true,
        render: (r) => <span className="nrv-num">{fmtUsd(r.tvl)}</span>,
      },
      {
        key: 'market_cap',
        header: t('radar.colMktCap'),
        align: 'right',
        sortable: true,
        render: (r) => <span className="nrv-num text-muted">{fmtUsd(r.market_cap)}</span>,
      },
    ],
    [t],
  );

  if (isLoading) {
    return (
      <div className="page-grid">
        <SectionHeader title={t('radar.title')} subtitle={t('shared.loadingSvc')} />
        <LoadingSpinner />
      </div>
    );
  }
  if (isError || data == null) {
    return (
      <div className="page-grid">
        <SectionHeader title={t('radar.title')} />
        <EmptyState
          title={t('shared.unreachable')}
          message={t('radar.unreachableMsg', { error: String((error as Error)?.message ?? '') })}
        />
      </div>
    );
  }

  const stageCounts: Record<string, number> = {};
  for (const [stage, ids] of Object.entries(data.by_stage)) stageCounts[stage] = ids.length;
  const totalTvl = data.narratives.reduce((sum, n) => sum + (n.tvl ?? 0), 0);

  const aiColumn: Column<NarrativeRow> = {
    key: 'ai',
    header: t('shared.colAi'),
    align: 'right',
    render: (r) => (
      <button
        className="nrv-an__cell-btn"
        disabled={!aiAvailable}
        title={aiAvailable ? t('radar.cellTitle') : t('shared.aiUnavailable')}
        onClick={() => setModal({ mode: 'narrative', narrativeId: r.id, name: r.name })}
      >
        AI
      </button>
    ),
  };
  const allColumns = [...columns, aiColumn];

  return (
    <div className="page-grid">
      <SectionHeader
        title={t('radar.title')}
        subtitle={t('radar.subtitle', {
          n: data.narratives.length,
          asOf: t('shared.asOf', { time: fmtDateTime(data.generated_at) }),
        })}
        actions={
          <div className="nrv-an__actions">
            <button
              className="nrv-an__bulk-btn"
              disabled={!aiAvailable}
              title={aiAvailable ? t('radar.bulkTitle') : t('shared.aiUnavailable')}
              onClick={() => setModal({ mode: 'radar' })}
            >
              {t('radar.bulkBtn')}
            </button>
            <span className="nrv-advisory">{t('shared.advisory')}</span>
          </div>
        }
      />
      <IngestStatusNote />
      <div className="kpi-row">
        <MetricCard label={t('radar.narratives')} value={data.narratives.length} />
        <MetricCard label={t('radar.accelerating')} value={stageCounts.accelerating ?? 0} variant="success" />
        <MetricCard label={t('radar.mania')} value={stageCounts.mania ?? 0} variant="warning" />
        <MetricCard label={t('radar.exhaustion')} value={stageCounts.exhaustion ?? 0} variant="danger" />
        <MetricCard label={t('radar.rolledTvl')} value={fmtUsd(totalTvl)} />
      </div>
      <StageBar counts={stageCounts} total={data.narratives.length} />
      <DataTable
        columns={allColumns}
        data={data.narratives}
        pageSize={NARRATIVE_PAGE_SIZE}
        keyExtractor={(r) => r.id}
        stickyHeader
        maxHeight="calc(100vh - 340px)"
      />

      {modal !== null && (
        <RadarAnalysisModal
          {...(modal.mode === 'narrative'
            ? { mode: 'narrative', narrativeId: modal.narrativeId, name: modal.name }
            : { mode: 'radar' })}
          backends={backends}
          backend={backend}
          onBackendChange={setBackend}
          onClose={() => setModal(null)}
        />
      )}
    </div>
  );
}
