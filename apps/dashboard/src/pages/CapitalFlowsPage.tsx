import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { narrativeApi } from '@/api/narrative';
import type { EtfFlow, FlowRow } from '@/types/narrative';
import { DataTable, EmptyState, LoadingSpinner, MetricCard, SectionHeader, StatusBadge } from '@/components/ui';
import type { Column } from '@/components/ui';
import { fmtPct, fmtUsd, FLOW_STATUS, pnlClass } from '@/lib/narrativeFormat';
import { fmtDateTime } from '@/lib/format';
import { FlowAnalysisModal } from '@/components/narrative/analysis/modals';
import { useAnalysisControls } from '@/components/narrative/analysis/useAnalysisControls';
import { IngestStatusNote } from '@/components/narrative/IngestStatusNote';

/** Hundreds of narratives come back; the table shows them in pages of this many. */
const NARRATIVE_PAGE_SIZE = 50;

const ETF_VARIANT: Record<string, 'success' | 'danger' | 'default'> = {
  inflow: 'success',
  outflow: 'danger',
  neutral: 'default',
};

// US spot ETF net flow — latest settled daily flow as the headline, trailing-window sum as context.
function EtfCard({ flow, label }: { readonly flow: EtfFlow | undefined; readonly label: string }) {
  if (flow == null) return <MetricCard label={label} value="—" />;
  const win = flow.window_net_inflow;
  const dateTag = flow.latest_date == null ? '' : ` · ${flow.latest_date}`;
  return (
    <MetricCard
      label={`${label}${dateTag}`}
      value={flow.latest_net_inflow == null ? '—' : fmtUsd(flow.latest_net_inflow)}
      suffix={win == null ? undefined : `${flow.window_days}d ${fmtUsd(win)}`}
      variant={ETF_VARIANT[flow.direction] ?? 'default'}
    />
  );
}

function RotationBar({ score }: { readonly score: number }) {
  const half = Math.min(1, Math.abs(score)) * 50; // % of half-track
  const positive = score >= 0;
  return (
    <div className="nrv-rotbar">
      <div className="nrv-rotbar__track">
        <span className="nrv-rotbar__center" />
        <span
          className="nrv-rotbar__fill"
          style={{
            left: positive ? '50%' : `${50 - half}%`,
            width: `${half}%`,
            background: positive ? 'var(--color-green)' : 'var(--color-red)',
          }}
        />
      </div>
      <span className={`nrv-rotbar__val ${pnlClass(score)}`}>{score.toFixed(2)}</span>
    </div>
  );
}

const REGIME_VARIANT: Record<string, 'success' | 'danger' | 'default'> = {
  risk_on: 'success',
  risk_off: 'danger',
  neutral: 'default',
};

export function CapitalFlowsPage() {
  const { t } = useTranslation('narrative');
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['narrative-capital-flows'],
    queryFn: narrativeApi.getCapitalFlows,
  });
  const { backends, aiAvailable, backend, setBackend } = useAnalysisControls();
  const [flowModalOpen, setFlowModalOpen] = useState(false);

  const riskLabel: Record<string, string> = useMemo(
    () => ({
      risk_on: t('flows.riskOn'),
      risk_off: t('flows.riskOff'),
      neutral: t('flows.neutral'),
    }),
    [t],
  );

  const columns = useMemo<Array<Column<FlowRow>>>(
    () => [
      {
        key: 'name',
        header: t('flows.colNarrative'),
        sortable: true,
        render: (r) => <span className="nrv-sym">{r.name}</span>,
      },
      {
        key: 'direction',
        header: t('flows.colFlow'),
        sortable: true,
        render: (r) => <StatusBadge status={FLOW_STATUS[r.direction] ?? 'unknown'} term={r.direction} size="sm" />,
      },
      {
        key: 'rotation_score',
        header: t('flows.colRotation'),
        align: 'right',
        sortable: true,
        render: (r) => <RotationBar score={r.rotation_score} />,
      },
      {
        key: 'mcap_share',
        header: t('flows.colMktShare'),
        align: 'right',
        sortable: true,
        render: (r) => <span className="nrv-num text-muted">{(r.mcap_share * 100).toFixed(2)}%</span>,
      },
      {
        key: 'mcap_share_change',
        header: t('flows.colShareDelta'),
        align: 'right',
        sortable: true,
        render: (r) => (
          <span className={`${pnlClass(r.mcap_share_change)} nrv-num`}>{fmtPct(r.mcap_share_change)}</span>
        ),
      },
      {
        key: 'mcap_flow_usd',
        header: t('flows.colNetFlow'),
        align: 'right',
        sortable: true,
        render: (r) => <span className={`${pnlClass(r.mcap_flow_usd)} nrv-num`}>{fmtUsd(r.mcap_flow_usd)}</span>,
      },
      {
        key: 'market_cap',
        header: t('flows.colMktCap'),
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
        <SectionHeader title={t('flows.title')} subtitle={t('shared.loadingSvc')} />
        <LoadingSpinner />
      </div>
    );
  }
  if (isError || data == null) {
    return (
      <div className="page-grid">
        <SectionHeader title={t('flows.title')} />
        <EmptyState title={t('shared.unreachable')} message={String((error as Error)?.message ?? '')} />
      </div>
    );
  }

  const { regime } = data;
  const inflows = (data.by_direction.inflow ?? []).length;
  const outflows = (data.by_direction.outflow ?? []).length;
  const mcap30 = regime.total_mcap_momentum['30d'];
  const etfById = new Map(data.etf_flows.map((e) => [e.id, e] as const));

  return (
    <div className="page-grid">
      <SectionHeader
        title={t('flows.title')}
        subtitle={t('flows.subtitle', { asOf: t('shared.asOf', { time: fmtDateTime(data.generated_at) }) })}
        actions={
          <div className="nrv-an__actions">
            <button
              className="nrv-an__bulk-btn"
              disabled={!aiAvailable}
              title={aiAvailable ? t('flows.bulkTitle') : t('shared.aiUnavailable')}
              onClick={() => setFlowModalOpen(true)}
            >
              {t('flows.bulkBtn')}
            </button>
            <span className="nrv-advisory">{t('shared.advisory')}</span>
          </div>
        }
      />
      <IngestStatusNote />
      <div className="kpi-row">
        <MetricCard
          label={t('flows.macroRegime')}
          value={riskLabel[regime.risk_state] ?? regime.risk_state}
          variant={REGIME_VARIANT[regime.risk_state] ?? 'default'}
        />
        <MetricCard
          label={t('flows.totalMktCap')}
          value={fmtUsd(regime.total_market_cap)}
          change={mcap30 == null ? undefined : mcap30 * 100}
          changePeriod="30d"
        />
        <MetricCard
          label={t('flows.btcDominance')}
          value={regime.btc_dominance == null ? '—' : `${regime.btc_dominance.toFixed(1)}%`}
        />
        <MetricCard label={t('flows.stablecoins')} value={fmtUsd(regime.stablecoin.supply)} />
        <MetricCard label={t('flows.rotatingIn')} value={inflows} variant="success" />
        <MetricCard label={t('flows.rotatingOut')} value={outflows} variant="danger" />
      </div>
      <SectionHeader title={t('flows.instFlows')} subtitle={t('flows.instSub')} />
      <div className="kpi-row">
        <EtfCard flow={etfById.get('us-btc-spot')} label={t('flows.btcEtf')} />
        <EtfCard flow={etfById.get('us-eth-spot')} label={t('flows.ethEtf')} />
      </div>
      <DataTable
        columns={columns}
        data={data.narratives}
        pageSize={NARRATIVE_PAGE_SIZE}
        keyExtractor={(r) => r.id}
        stickyHeader
        maxHeight="calc(100vh - 300px)"
      />

      {flowModalOpen && (
        <FlowAnalysisModal
          backends={backends}
          backend={backend}
          onBackendChange={setBackend}
          onClose={() => setFlowModalOpen(false)}
        />
      )}
    </div>
  );
}
