import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, MiniChart, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import type { Position } from '@/types';
import { isDownstreamError } from '@/types/overview';
import { useDashboardOverview, useSystemHealth } from '@/hooks/useDashboardOverview';
import { drawdownPct, equitySeries, serviceRows } from '@/lib/overview';
import { openPaperPositions } from '@/lib/paper';
import type { ServiceRow } from '@/lib/overview';

// The platform is paper-only; the overview always reads the paper book.
const ENVIRONMENT = 'paper';
const DASH = '—';
const DRAWDOWN_DANGER_PCT = 5;
const DRAWDOWN_WARNING_PCT = 2;

function money(value: number): string {
  return value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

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

function buildServiceColumns(t: TFunction<['common', 'trading']>): ReadonlyArray<Column<ServiceRow>> {
  return [
    { key: 'name', header: t('common:overview.colService') },
    {
      key: 'status',
      header: t('trading:cols.status'),
      render: (row) => <StatusBadge status={row.status} pulse={row.status !== 'healthy'} />,
    },
  ];
}

function drawdownVariant(pct: number): 'danger' | 'warning' | 'default' {
  if (pct > DRAWDOWN_DANGER_PCT) return 'danger';
  if (pct > DRAWDOWN_WARNING_PCT) return 'warning';
  return 'default';
}

export function OverviewPage() {
  const { t } = useTranslation(['common', 'trading']);
  const positionColumns = useMemo(() => buildPositionColumns(t), [t]);
  const serviceColumns = useMemo(() => buildServiceColumns(t), [t]);

  const overviewQuery = useDashboardOverview(ENVIRONMENT);
  const healthQuery = useSystemHealth();
  const overview = overviewQuery.data;
  const isLoading = overviewQuery.isPending;

  const balance = overview && !isDownstreamError(overview.portfolio) ? overview.portfolio : null;
  const positions = useMemo(
    () => (overview && !isDownstreamError(overview.positions) ? openPaperPositions(overview.positions) : []),
    [overview],
  );
  const positionsKnown = overview !== undefined && !isDownstreamError(overview.positions);
  const strategyCount =
    overview && !isDownstreamError(overview.active_strategies) ? overview.active_strategies.length : null;
  const equityData = useMemo(
    () => (overview && !isDownstreamError(overview.snapshots) ? equitySeries(overview.snapshots) : []),
    [overview],
  );
  const services = useMemo(() => (healthQuery.data ? serviceRows(healthQuery.data) : []), [healthQuery.data]);
  const drawdown = balance ? drawdownPct(balance) : null;

  return (
    <div className="page-grid">
      <SectionHeader title={t('common:topbar.executiveOverview')} subtitle={t('common:overview.subtitle')} />

      {overviewQuery.isError && (
        <p className="text-xs" style={{ color: 'var(--color-red)' }} role="alert">
          {overviewQuery.error.message}
        </p>
      )}

      <div className="kpi-row">
        <MetricCard
          label={t('trading:kpi.totalEquity')}
          value={balance ? money(balance.total_equity) : DASH}
          prefix={balance ? '$' : undefined}
          change={balance && balance.total_equity > 0 ? (balance.realized_pnl_today / balance.total_equity) * 100 : undefined}
          changePeriod={t('common:overview.today')}
          loading={isLoading}
        />
        <MetricCard
          label={t('trading:kpi.unrealizedPnl')}
          value={balance ? money(balance.unrealized_pnl) : DASH}
          prefix={balance ? '$' : undefined}
          variant={!balance ? 'default' : balance.unrealized_pnl >= 0 ? 'success' : 'danger'}
          loading={isLoading}
        />
        <MetricCard
          label={t('trading:portfolio.drawdown')}
          value={drawdown === null ? DASH : drawdown.toFixed(2)}
          suffix={drawdown === null ? undefined : '%'}
          variant={drawdown === null ? 'default' : drawdownVariant(drawdown)}
          loading={isLoading}
        />
        <MetricCard
          label={t('common:overview.activePositions')}
          value={positionsKnown ? positions.length : DASH}
          loading={isLoading}
        />
        <MetricCard
          label={t('common:overview.activeStrategies')}
          value={strategyCount ?? DASH}
          loading={isLoading}
        />
      </div>

      <div className="card">
        <div className="flex items-center justify-between" style={{ marginBottom: '12px' }}>
          <span className="text-sm font-semibold text-secondary">{t('common:overview.equityCurve')}</span>
        </div>
        {equityData.length > 1 ? (
          <MiniChart data={equityData} height={120} color="var(--color-primary)" />
        ) : (
          <p className="text-xs text-secondary">{t('common:overview.noEquityHistory')}</p>
        )}
      </div>

      <div className="section-grid section-grid--2">
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{ padding: '16px 16px 0' }}>
            <span className="text-sm font-semibold text-secondary">{t('trading:wallet.openPositions')}</span>
          </div>
          <DataTable
            columns={positionColumns}
            data={positions}
            keyExtractor={(r) => r.id}
            loading={isLoading}
            emptyMessage={positionsKnown ? t('common:overview.noPositions') : t('common:overview.unavailable')}
            compact
            stickyHeader
            maxHeight="320px"
          />
        </div>

        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{ padding: '16px 16px 0' }}>
            <span className="text-sm font-semibold text-secondary">{t('common:overview.serviceHealth')}</span>
          </div>
          <DataTable
            columns={serviceColumns}
            data={services}
            keyExtractor={(r) => r.name}
            loading={healthQuery.isPending}
            emptyMessage={t('common:overview.unavailable')}
            compact
          />
        </div>
      </div>
    </div>
  );
}
