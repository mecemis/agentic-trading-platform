import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { narrativeApi } from '@/api/narrative';
import type { TokenRow } from '@/types/narrative';
import { DataTable, EmptyState, LoadingSpinner, MetricCard, SectionHeader, StatusBadge } from '@/components/ui';
import type { Column } from '@/components/ui';
import { fmtPct, fmtUsd, pnlClass, TIER_COLOR, TIER_STATUS, unlockColor } from '@/lib/narrativeFormat';
import { OpportunityAnalysisModal } from '@/components/narrative/OpportunityAnalysisModal';
import { useAnalysisControls } from '@/components/narrative/analysis/useAnalysisControls';
import { IngestStatusNote } from '@/components/narrative/IngestStatusNote';

type ModalState =
  { readonly mode: 'market' } | { readonly mode: 'token'; readonly tokenId: string; readonly symbol: string | null };

export function OpportunitiesPage() {
  const { t } = useTranslation('narrative');
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['narrative-opportunities'],
    queryFn: narrativeApi.getOpportunities,
  });
  const { backends, aiAvailable, backend, setBackend } = useAnalysisControls();
  const [modal, setModal] = useState<ModalState | null>(null);

  const columns = useMemo<Array<Column<TokenRow>>>(
    () => [
      {
        key: 'symbol',
        header: t('opp.colToken'),
        sortable: true,
        render: (r) => (
          <span>
            <span className="nrv-sym">{r.symbol ?? r.id}</span>
            {r.name != null && <span className="nrv-sub"> {r.name}</span>}
          </span>
        ),
      },
      {
        key: 'score',
        header: t('opp.colScore'),
        align: 'right',
        sortable: true,
        render: (r) => (
          <div className="nrv-meter">
            <div className="nrv-bar">
              <div
                className="nrv-bar__fill"
                style={{ width: `${r.score * 100}%`, background: TIER_COLOR[r.risk_tier] ?? 'var(--color-primary)' }}
              />
            </div>
            <span className="nrv-meter__val">{r.score.toFixed(2)}</span>
          </div>
        ),
      },
      {
        key: 'm7d',
        header: t('opp.col7d'),
        align: 'right',
        render: (r) => {
          const v = r.features.momentum_7d;
          return v == null ? (
            <span className="nrv-num text-muted">—</span>
          ) : (
            <span className={`${pnlClass(v)} nrv-num`}>{fmtPct(v)}</span>
          );
        },
      },
      {
        key: 'risk_tier',
        header: t('opp.colRisk'),
        sortable: true,
        render: (r) => <StatusBadge status={TIER_STATUS[r.risk_tier] ?? 'unknown'} label={r.risk_tier} size="sm" />,
      },
      {
        key: 'market_cap',
        header: t('opp.colMktCap'),
        align: 'right',
        sortable: true,
        render: (r) => <span className="nrv-num">{fmtUsd(r.market_cap)}</span>,
      },
      {
        key: 'fdv',
        header: t('opp.colFdv'),
        align: 'right',
        render: (r) => {
          const v = r.features.fdv_mcap_ratio;
          return <span className="nrv-num text-muted">{v == null ? '—' : `${v.toFixed(1)}×`}</span>;
        },
      },
      {
        key: 'unlock',
        header: t('opp.colUnlock'),
        align: 'right',
        render: (r) => {
          const v = r.features.unlock_risk;
          const insider = r.features.insider_allocation_pct;
          const nextTs = r.features.unlock_next_ts;
          const days = nextTs == null ? null : Math.max(0, Math.round((nextTs * 1000 - Date.now()) / 86_400_000));
          const tip: string[] = [];
          if (insider != null) tip.push(t('opp.tipInsider', { pct: insider.toFixed(0) }));
          if (days != null) tip.push(t('opp.tipNextUnlock', { days }));
          return (
            <span
              className="nrv-num"
              style={{ color: unlockColor(v) }}
              title={tip.length ? tip.join(' · ') : undefined}
            >
              {v == null ? '—' : (v * 100).toFixed(0)}
              {insider != null && insider > 0 && (
                <span className="text-muted" style={{ fontSize: '0.82em' }}>
                  {' '}
                  ·{insider.toFixed(0)}i
                </span>
              )}
              {days != null && days <= 45 && (
                <span className="text-muted" style={{ fontSize: '0.82em' }}>
                  {' '}
                  ·{days}d
                </span>
              )}
            </span>
          );
        },
      },
      {
        key: 'liq',
        header: t('opp.colLiq'),
        align: 'right',
        render: (r) => {
          const v = r.features.liquidity_ratio;
          return <span className="nrv-num text-muted">{v == null ? '—' : `${(v * 100).toFixed(1)}%`}</span>;
        },
      },
      {
        key: 'pairs',
        header: t('opp.colPairs'),
        align: 'right',
        render: (r) => {
          const b = r.features.listing_breadth;
          if (b == null) return <span className="nrv-num text-muted">—</span>;
          const chg = r.features.listing_change;
          const isNew = r.features.new_listing != null && r.features.new_listing > 0;
          const count = b >= 1000 ? `${(b / 1000).toFixed(1)}k` : `${b.toFixed(0)}`;
          return (
            <span className="nrv-num">
              {isNew && <span className="text-green">{t('opp.new')}</span>}
              {count}
              {chg != null && chg !== 0 && <span className={pnlClass(chg)}> {chg > 0 ? '▲' : '▼'}</span>}
            </span>
          );
        },
      },
      {
        key: 'signals',
        header: t('opp.colBackers'),
        render: (r) => {
          // SoSoValue funding profile when present: lead investor + total raised.
          const backers = r.vc_backers ?? [];
          if (backers.length > 0) {
            const raised = r.features.vc_total_raised;
            const more = backers.length > 1 ? ` +${backers.length - 1}` : '';
            const amt = raised != null && raised > 0 ? ` · ${fmtUsd(raised)}` : '';
            return (
              <span
                className="nrv-num text-muted"
                title={`${backers.join(', ')}${r.vc_latest_round ? ` — ${r.vc_latest_round}` : ''}`}
              >
                {backers[0]}
                {more}
                {amt}
              </span>
            );
          }
          // Fallback: CoinMarketCap VC / CEX tags.
          const vc = r.features.vc_backed;
          const cex = r.features.cex_listed;
          const parts: string[] = [];
          if (vc != null && vc > 0) parts.push(`${vc.toFixed(0)} VC`);
          if (cex != null && cex > 0) parts.push('CEX');
          return <span className="nrv-num text-muted">{parts.length > 0 ? parts.join(' · ') : '—'}</span>;
        },
      },
      {
        key: 'smart',
        header: t('opp.colSmart'),
        align: 'right',
        render: (r) => {
          // 7d net DEX inflow from large non-exchange wallets (Dune). Display-only
          // monitoring filter — entity-excluded netflow, NOT profitability-verified.
          const net = r.features.smart_money_net_inflow;
          if (net == null) return <span className="nrv-num text-muted">—</span>;
          const wallets = r.features.smart_money_wallets;
          const tip = t('opp.tipSmart', {
            wallets: wallets != null ? t('opp.tipSmartWallets', { n: wallets.toFixed(0) }) : '',
          });
          return (
            <span className={`${pnlClass(net)} nrv-num`} title={tip}>
              {net > 0 ? '+' : '-'}
              {fmtUsd(Math.abs(net))}
              {wallets != null && wallets > 0 && (
                <span className="text-muted" style={{ fontSize: '0.82em' }}>
                  {' '}
                  ·{wallets.toFixed(0)}w
                </span>
              )}
            </span>
          );
        },
      },
      {
        key: 'dev',
        header: t('opp.colDev'),
        align: 'right',
        render: (r) => {
          const commits = r.features.dev_commits_4w;
          if (commits != null && commits > 0) {
            return <span className="nrv-num text-green">{commits.toFixed(0)}c</span>;
          }
          const stars = r.features.dev_stars;
          if (stars != null) {
            const s = stars >= 1000 ? `${(stars / 1000).toFixed(1)}k` : stars.toFixed(0);
            return <span className="nrv-num text-muted">{s}★</span>;
          }
          return <span className="nrv-num text-muted">—</span>;
        },
      },
    ],
    [t],
  );

  if (isLoading) {
    return (
      <div className="page-grid">
        <SectionHeader title={t('opp.title')} subtitle={t('shared.loading')} />
        <LoadingSpinner />
      </div>
    );
  }
  if (isError || data == null) {
    return (
      <div className="page-grid">
        <SectionHeader title={t('opp.title')} />
        <EmptyState title={t('shared.unreachable')} message={String((error as Error)?.message ?? '')} />
      </div>
    );
  }

  const low = (data.by_risk_tier.low ?? []).length;
  const medium = (data.by_risk_tier.medium ?? []).length;
  const high = (data.by_risk_tier.high ?? []).length;

  const aiColumn: Column<TokenRow> = {
    key: 'ai',
    header: t('shared.colAi'),
    align: 'right',
    render: (r) => (
      <button
        className="nrv-an__cell-btn"
        disabled={!aiAvailable}
        title={aiAvailable ? t('opp.cellTitle') : t('shared.aiUnavailable')}
        onClick={() => setModal({ mode: 'token', tokenId: r.id, symbol: r.symbol })}
      >
        AI
      </button>
    ),
  };
  const allColumns = [...columns, aiColumn];

  return (
    <div className="page-grid">
      <SectionHeader
        title={t('opp.title')}
        subtitle={t('opp.subtitle', { n: data.tokens.length })}
        actions={
          <div className="nrv-an__actions">
            <button
              className="nrv-an__bulk-btn"
              disabled={!aiAvailable}
              title={aiAvailable ? t('opp.bulkTitle') : t('shared.aiUnavailable')}
              onClick={() => setModal({ mode: 'market' })}
            >
              {t('opp.bulkBtn')}
            </button>
            <span className="nrv-advisory">{t('shared.advisory')}</span>
          </div>
        }
      />
      <IngestStatusNote />
      <div className="kpi-row">
        <MetricCard label={t('opp.scoredTokens')} value={data.tokens.length} />
        <MetricCard label={t('opp.lowRisk')} value={low} variant="success" />
        <MetricCard label={t('opp.mediumRisk')} value={medium} variant="warning" />
        <MetricCard label={t('opp.highRisk')} value={high} variant="danger" />
      </div>
      <DataTable
        columns={allColumns}
        data={data.tokens}
        keyExtractor={(r) => r.id}
        stickyHeader
        maxHeight="calc(100vh - 300px)"
      />

      {modal !== null && (
        <OpportunityAnalysisModal
          mode={modal.mode}
          tokenId={modal.mode === 'token' ? modal.tokenId : undefined}
          symbol={modal.mode === 'token' ? modal.symbol : undefined}
          backends={backends}
          backend={backend}
          onBackendChange={setBackend}
          onClose={() => setModal(null)}
        />
      )}
    </div>
  );
}
