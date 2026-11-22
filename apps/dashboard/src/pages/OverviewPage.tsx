import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { usePortfolioStore } from '@/stores/portfolioStore';
import { MetricCard, StatusBadge, DataTable, MiniChart, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import type { Position, Alert, ServiceHealth } from '@/types';
import {
  mockPortfolioSnapshot,
  mockPositions,
  mockAlerts,
  mockServiceHealth,
  mockEquityCurve,
  mockRecentRiskEvaluations,
} from '@/mocks/data';

function buildPositionColumns(t: TFunction<['common', 'trading']>): ReadonlyArray<Column<Position>> {
  return [
  { key: 'symbol', header: t('trading:cols.symbol'), sortable: true },
  { key: 'strategyId', header: t('trading:cols.strategy'), sortable: true },
  {
    key: 'side',
    header: t('trading:cols.side'),
    render: (row) => (
      <span className={row.side === 'long' ? 'text-green' : 'text-red'}>
        {row.side.toUpperCase()}
      </span>
    ),
  },
  { key: 'quantity', header: t('trading:cols.qty'), align: 'right', sortable: true },
  {
    key: 'unrealizedPnl',
    header: t('trading:cols.unrealizedPnl'),
    align: 'right',
    sortable: true,
    render: (row) => (
      <span className={row.unrealizedPnl >= 0 ? 'text-green' : 'text-red'}>
        ${row.unrealizedPnl.toFixed(2)}
      </span>
    ),
  },
  ];
}

function buildAlertColumns(t: TFunction<['common', 'trading']>): ReadonlyArray<Column<Alert>> {
  return [
  {
    key: 'severity',
    header: t('common:overview.colSev'),
    width: '60px',
    render: (row) => <StatusBadge status={row.severity} />,
  },
  { key: 'title', header: t('common:overview.colAlert') },
  {
    key: 'status',
    header: t('trading:cols.status'),
    render: (row) => <StatusBadge status={row.status} />,
  },
  ];
}

function buildServiceColumns(t: TFunction<['common', 'trading']>): ReadonlyArray<Column<ServiceHealth>> {
  return [
  { key: 'name', header: t('common:overview.colService') },
  {
    key: 'status',
    header: t('trading:cols.status'),
    render: (row) => <StatusBadge status={row.status} pulse={row.status !== 'healthy'} />,
  },
  {
    key: 'latencyMs',
    header: t('trading:cols.latency'),
    align: 'right',
    render: (row) => <span className="font-mono">{row.latencyMs ?? '\u2014'}ms</span>,
  },
  ];
}

export function OverviewPage() {
  const { t } = useTranslation(['common', 'trading']);
  const positionColumns = useMemo(() => buildPositionColumns(t), [t]);
  const alertColumns = useMemo(() => buildAlertColumns(t), [t]);
  const serviceColumns = useMemo(() => buildServiceColumns(t), [t]);
  const storeEquity = usePortfolioStore((s) => s.totalEquity);
  const snap = mockPortfolioSnapshot;
  const equity = storeEquity > 0 ? storeEquity : snap.totalEquity;

  const equityData = useMemo(
    () => mockEquityCurve.map((p) => ({ value: p.equity })),
    [],
  );

  const activeAlerts = useMemo(
    () => mockAlerts.filter((a) => a.status === 'active' || a.status === 'acknowledged'),
    [],
  );

  const riskApprovalRate = useMemo(() => {
    const total = mockRecentRiskEvaluations.length;
    const approved = mockRecentRiskEvaluations.filter((e) => e.verdict === 'approved').length;
    return total > 0 ? ((approved / total) * 100).toFixed(0) : '\u2014';
  }, []);

  return (
    <div className="page-grid">
      <SectionHeader title={t('common:topbar.executiveOverview')} subtitle={t('common:overview.subtitle')} />

      <div className="kpi-row">
        <MetricCard
          label={t('trading:kpi.totalEquity')}
          value={equity.toLocaleString('en-US', { maximumFractionDigits: 2 })}
          prefix="$"
          change={(snap.realizedPnlToday / snap.totalEquity) * 100}
          changePeriod={t('common:overview.today')}
        />
        <MetricCard
          label={t('trading:kpi.unrealizedPnl')}
          value={snap.unrealizedPnl.toLocaleString('en-US', { maximumFractionDigits: 2 })}
          prefix="$"
          variant={snap.unrealizedPnl >= 0 ? 'success' : 'danger'}
        />
        <MetricCard
          label={t('trading:portfolio.drawdown')}
          value={snap.drawdownFromPeak.toFixed(2)}
          suffix="%"
          variant={snap.drawdownFromPeak > 5 ? 'danger' : snap.drawdownFromPeak > 2 ? 'warning' : 'default'}
        />
        <MetricCard
          label={t('common:overview.activePositions')}
          value={snap.activePositions}
        />
        <MetricCard
          label={t('common:overview.activeStrategies')}
          value={snap.activeStrategies}
        />
        <MetricCard
          label={t('common:overview.riskApprovalRate')}
          value={riskApprovalRate}
          suffix="%"
        />
      </div>

      <div className="card">
        <div className="flex items-center justify-between" style={{ marginBottom: '12px' }}>
          <span className="text-sm font-semibold text-secondary">{t('common:overview.equityCurve')}</span>
        </div>
        <MiniChart data={equityData} width={900} height={120} color="var(--color-primary)" />
      </div>

      <div className="section-grid section-grid--2">
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{ padding: '16px 16px 0' }}>
            <span className="text-sm font-semibold text-secondary">{t('trading:wallet.openPositions')}</span>
          </div>
          <DataTable
            columns={positionColumns}
            data={mockPositions}
            keyExtractor={(r) => r.id}
            compact
            stickyHeader
            maxHeight="320px"
          />
        </div>

        <div className="flex flex-col gap-4">
          <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
            <div style={{ padding: '16px 16px 0' }}>
              <span className="text-sm font-semibold text-secondary">{t('common:overview.activeAlerts')}</span>
            </div>
            <DataTable
              columns={alertColumns}
              data={activeAlerts}
              keyExtractor={(r) => r.id}
              compact
              emptyMessage={t('common:overview.noActiveAlerts')}
            />
          </div>

          <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
            <div style={{ padding: '16px 16px 0' }}>
              <span className="text-sm font-semibold text-secondary">{t('common:overview.serviceHealth')}</span>
            </div>
            <DataTable
              columns={serviceColumns}
              data={mockServiceHealth.slice(0, 5)}
              keyExtractor={(r) => r.name}
              compact
            />
          </div>
        </div>
      </div>
    </div>
  );
}
