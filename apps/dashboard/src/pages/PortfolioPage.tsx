import { useMemo } from 'react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, DataTable, MiniChart, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import { isDownstreamError } from '@/types/overview';
import type { DownstreamError } from '@/types/overview';
import { useDashboardPortfolio } from '@/hooks/useDashboardOverview';
import { buildPositionColumns } from '@/components/portfolio/positionColumns';
import { openPaperPositions } from '@/lib/paper';
import { drawdownPct, equitySeries } from '@/lib/overview';
import { allocationRows, assetRows, drawdownSeries, pnlByStrategy, strategyExposureRows } from '@/lib/portfolio';
import type { AllocationRow, AssetRow, PnlRow, StrategyExposureRow } from '@/lib/portfolio';
import { fmtPct, fmtPrice, fmtUsd } from '@/lib/format';

// The platform is paper-only; the portfolio page reads the paper book.
const ENVIRONMENT = 'paper';
const DASH = '—';
const HHI_WARNING = 0.35;
const DRAWDOWN_DANGER_PCT = 5;
const DRIFT_WARNING_PCT = 10;

type Tr = TFunction<['trading', 'common']>;

/** The slot's value, or null when the gateway reported that part as failed. */
function known<T>(value: T | DownstreamError | undefined): T | null {
  return value === undefined || isDownstreamError(value) ? null : value;
}

function signedUsd(value: number, className = ''): ReactNode {
  return <span className={`${value >= 0 ? 'text-green' : 'text-red'} font-mono ${className}`}>{fmtUsd(value)}</span>;
}

function buildAssetCols(t: Tr): ReadonlyArray<Column<AssetRow>> {
  return [
    { key: 'symbol', header: t('portfolio.colAsset'), sortable: true },
    {
      key: 'netNotional',
      header: t('portfolio.colNetNotional'),
      align: 'right',
      sortable: true,
      render: (row) => signedUsd(row.netNotional),
    },
    {
      key: 'weightPct',
      header: t('portfolio.colPctPortfolio'),
      align: 'right',
      render: (row) => <span className="font-mono">{fmtPct(row.weightPct, 1)}</span>,
    },
    { key: 'strategyCount', header: t('portfolio.colStrategies'), align: 'right' },
  ];
}

function buildStrategyCols(t: Tr): ReadonlyArray<Column<StrategyExposureRow>> {
  return [
    { key: 'strategyId', header: t('cols.strategy'), sortable: true },
    {
      key: 'currentWeightPct',
      header: t('portfolio.colPctPortfolio'),
      align: 'right',
      sortable: true,
      render: (row) => <span className="font-mono">{fmtPct(row.currentWeightPct, 1)}</span>,
    },
    { key: 'positionCount', header: t('portfolio.colPositions'), align: 'right' },
    {
      key: 'pnlContribution',
      header: t('portfolio.colPnlContribution'),
      align: 'right',
      render: (row) => signedUsd(row.pnlContribution),
    },
  ];
}

function buildPnlCols(t: Tr): ReadonlyArray<Column<PnlRow>> {
  return [
    { key: 'strategyId', header: t('cols.strategy'), sortable: true },
    { key: 'realized', header: t('portfolio.colRealized'), align: 'right', render: (row) => signedUsd(row.realized) },
    {
      key: 'unrealized',
      header: t('portfolio.colUnrealized'),
      align: 'right',
      render: (row) => signedUsd(row.unrealized),
    },
    {
      key: 'total',
      header: t('portfolio.colTotal'),
      align: 'right',
      sortable: true,
      render: (row) => signedUsd(row.total, 'font-semibold'),
    },
  ];
}

function buildAllocCols(t: Tr): ReadonlyArray<Column<AllocationRow>> {
  const pctCell = (value: number) => <span className="font-mono">{fmtPct(value, 0)}</span>;
  return [
    { key: 'strategyId', header: t('cols.strategy') },
    {
      key: 'allocatedPct',
      header: t('portfolio.colTarget'),
      align: 'right',
      render: (row) => pctCell(row.allocatedPct),
    },
    { key: 'currentPct', header: t('portfolio.colCurrent'), align: 'right', render: (row) => pctCell(row.currentPct) },
    { key: 'maxPct', header: t('portfolio.colMax'), align: 'right', render: (row) => pctCell(row.maxPct) },
    {
      key: 'driftPct',
      header: t('portfolio.colDrift'),
      align: 'right',
      render: (row) =>
        row.driftPct === null ? (
          <span className="font-mono text-secondary">{DASH}</span>
        ) : (
          <span
            className={`font-mono ${Math.abs(row.driftPct) > DRIFT_WARNING_PCT ? 'text-yellow' : 'text-secondary'}`}
          >
            {fmtPct(row.driftPct, 2, { signed: true })}
          </span>
        ),
    },
  ];
}

function TableCard({ title, children }: { readonly title: string; readonly children: ReactNode }) {
  return (
    <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
      <div style={{ padding: '16px 16px 0' }}>
        <span className="text-sm font-semibold text-secondary">{title}</span>
      </div>
      {children}
    </div>
  );
}

function HistoryCard(props: {
  readonly title: string;
  readonly data: ReadonlyArray<{ value: number }>;
  readonly color: string;
  readonly emptyText: string;
}) {
  return (
    <div className="card">
      <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 12 }}>
        {props.title}
      </span>
      {props.data.length > 1 ? (
        <MiniChart data={props.data} width={420} height={100} color={props.color} />
      ) : (
        <p className="text-xs text-secondary">{props.emptyText}</p>
      )}
    </div>
  );
}

export function PortfolioPage() {
  const { t } = useTranslation(['trading', 'common']);
  const query = useDashboardPortfolio(ENVIRONMENT);
  const data = query.data;
  const isLoading = query.isPending;

  const cols = useMemo(
    () => ({
      asset: buildAssetCols(t),
      strategy: buildStrategyCols(t),
      pnl: buildPnlCols(t),
      alloc: buildAllocCols(t),
      open: buildPositionColumns(t),
    }),
    [t],
  );

  const balance = known(data?.balance);
  const analytics = known(data?.analytics);
  const positions = known(data?.positions);
  const allocations = known(data?.allocations);
  const snapshots = known(data?.snapshots);

  const view = useMemo(
    () => ({
      assets: analytics ? assetRows(analytics) : [],
      strategies: analytics ? strategyExposureRows(analytics) : [],
      pnl: positions ? pnlByStrategy(positions) : [],
      open: positions ? openPaperPositions(positions) : [],
      allocations: allocations ? allocationRows(allocations) : [],
      equity: snapshots ? equitySeries(snapshots) : [],
      drawdown: snapshots ? drawdownSeries(snapshots) : [],
    }),
    [analytics, positions, allocations, snapshots],
  );

  const unavailable = t('common:overview.unavailable');
  const emptyOr = (part: unknown) => (data !== undefined && part === null ? unavailable : undefined);
  const drawdown = balance ? drawdownPct(balance) : null;
  const hhi = analytics?.concentration_hhi ?? null;

  return (
    <div className="page-grid">
      <SectionHeader title={t('portfolio.title')} subtitle={t('portfolio.subtitle')} />

      {query.isError && (
        <p className="text-xs" style={{ color: 'var(--color-red)' }} role="alert">
          {query.error.message}
        </p>
      )}

      <div className="kpi-row">
        <MetricCard
          label={t('kpi.totalEquity')}
          value={balance ? fmtPrice(balance.total_equity) : DASH}
          prefix={balance ? '$' : undefined}
          loading={isLoading}
        />
        <MetricCard
          label={t('kpi.availableBalance')}
          value={balance ? fmtPrice(balance.available_balance) : DASH}
          prefix={balance ? '$' : undefined}
          loading={isLoading}
        />
        <MetricCard
          label={t('kpi.marginUsed')}
          value={balance ? fmtPrice(balance.margin_used) : DASH}
          prefix={balance ? '$' : undefined}
          loading={isLoading}
        />
        <MetricCard
          label={t('portfolio.concentration')}
          value={hhi === null ? DASH : hhi.toFixed(2)}
          variant={hhi !== null && hhi > HHI_WARNING ? 'warning' : 'default'}
          loading={isLoading}
        />
        <MetricCard
          label={t('portfolio.drawdown')}
          value={drawdown === null ? DASH : drawdown.toFixed(2)}
          suffix={drawdown === null ? undefined : '%'}
          variant={drawdown !== null && drawdown > DRAWDOWN_DANGER_PCT ? 'danger' : 'default'}
          loading={isLoading}
        />
      </div>

      <TableCard title={t('portfolio.openPositions')}>
        <DataTable
          columns={cols.open}
          data={view.open}
          keyExtractor={(r) => r.id}
          loading={isLoading}
          emptyMessage={emptyOr(positions) ?? t('paper.emptyPositions')}
          compact
        />
      </TableCard>

      <div className="section-grid section-grid--2">
        <HistoryCard
          title={t('portfolio.equityHistory')}
          data={view.equity}
          color="var(--color-primary)"
          emptyText={t('common:overview.noEquityHistory')}
        />
        <HistoryCard
          title={t('portfolio.drawdownHistory')}
          data={view.drawdown}
          color="var(--color-red)"
          emptyText={t('common:overview.noEquityHistory')}
        />
      </div>

      <div className="section-grid section-grid--2">
        <TableCard title={t('portfolio.exposureByAsset')}>
          <DataTable
            columns={cols.asset}
            data={view.assets}
            keyExtractor={(r) => r.symbol}
            loading={isLoading}
            emptyMessage={emptyOr(analytics)}
            compact
          />
        </TableCard>
        <TableCard title={t('portfolio.exposureByStrategy')}>
          <DataTable
            columns={cols.strategy}
            data={view.strategies}
            keyExtractor={(r) => r.strategyId}
            loading={isLoading}
            emptyMessage={emptyOr(analytics)}
            compact
          />
        </TableCard>
      </div>

      <div className="section-grid section-grid--2">
        <TableCard title={t('portfolio.pnlAttribution')}>
          <DataTable
            columns={cols.pnl}
            data={view.pnl}
            keyExtractor={(r) => r.strategyId}
            loading={isLoading}
            emptyMessage={emptyOr(positions)}
            compact
          />
        </TableCard>
        <TableCard title={t('portfolio.capitalAllocation')}>
          <DataTable
            columns={cols.alloc}
            data={view.allocations}
            keyExtractor={(r) => r.strategyId}
            loading={isLoading}
            emptyMessage={emptyOr(allocations)}
            compact
          />
        </TableCard>
      </div>
    </div>
  );
}
