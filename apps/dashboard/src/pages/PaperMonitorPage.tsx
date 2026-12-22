// Paper Monitor: the paper book's open positions (portfolio-state) and the
// simulated orders behind them (paper-execution), via /dashboard/paper.
import { useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, SectionHeader } from '@/components/ui';
import { ClosePosition } from '@/components/portfolio/ClosePosition';
import { ResetPaperAccount } from '@/components/portfolio/ResetPaperAccount';
import type { Column } from '@/components/ui';
import type { Position } from '@/types';
import { isDownstreamError } from '@/types/overview';
import { PAPER_ORDER_LIMIT, useDashboardPaper } from '@/hooks/useDashboardOverview';
import { openPaperPositions, paperOrderRows, paperStats } from '@/lib/paper';
import type { PaperOrderRow } from '@/lib/paper';
import { fmtDateTime, fmtPriceAuto, fmtQty, fmtUsd } from '@/lib/format';

const DASH = '—';

type Tr = TFunction<'trading'>;

function dash(): ReactNode {
  return <span className="text-secondary">{DASH}</span>;
}

function sideCell(side: string, positive: boolean): ReactNode {
  return <span className={positive ? 'text-green' : 'text-red'}>{side.toUpperCase()}</span>;
}

function buildPositionColumns(t: Tr): ReadonlyArray<Column<Position>> {
  return [
    { key: 'symbol', header: t('cols.symbol'), sortable: true },
    { key: 'strategyId', header: t('cols.strategy'), sortable: true },
    { key: 'side', header: t('cols.side'), render: (row) => sideCell(row.side, row.side === 'long') },
    {
      key: 'quantity',
      header: t('cols.qty'),
      align: 'right',
      render: (row) => <span className="font-mono">{fmtQty(row.quantity)}</span>,
    },
    {
      key: 'avgEntryPrice',
      header: t('cols.entry'),
      align: 'right',
      render: (row) => <span className="font-mono">{fmtPriceAuto(row.avgEntryPrice)}</span>,
    },
    {
      key: 'currentPrice',
      header: t('cols.current'),
      align: 'right',
      render: (row) => <span className="font-mono">{fmtPriceAuto(row.currentPrice)}</span>,
    },
    {
      key: 'unrealizedPnl',
      header: t('cols.unrealizedPnlShort'),
      align: 'right',
      sortable: true,
      render: (row) => (
        <span className={`font-mono ${row.unrealizedPnl >= 0 ? 'text-green' : 'text-red'}`}>
          {fmtUsd(row.unrealizedPnl)}
        </span>
      ),
    },
    {
      key: 'openedAt',
      header: t('cols.opened'),
      sortable: true,
      render: (row) => (row.openedAt ? <span className="font-mono text-xs">{fmtDateTime(row.openedAt)}</span> : dash()),
    },
    {
      key: 'id',
      header: '',
      render: (row) => <ClosePosition strategyId={row.strategyId} symbol={row.symbol} />,
    },
  ];
}

function buildOrderColumns(t: Tr): ReadonlyArray<Column<PaperOrderRow>> {
  return [
    {
      key: 'createdAt',
      header: t('cols.time'),
      sortable: true,
      render: (row) =>
        row.createdAt ? <span className="font-mono text-xs">{fmtDateTime(row.createdAt)}</span> : dash(),
    },
    { key: 'symbol', header: t('cols.symbol'), sortable: true },
    { key: 'strategyId', header: t('cols.strategy'), render: (row) => row.strategyId ?? dash() },
    { key: 'side', header: t('cols.side'), render: (row) => sideCell(row.side, row.side === 'buy') },
    { key: 'orderType', header: t('cols.type') },
    {
      key: 'quantity',
      header: t('cols.qty'),
      align: 'right',
      render: (row) => <span className="font-mono">{fmtQty(row.quantity)}</span>,
    },
    {
      key: 'filledQuantity',
      header: t('cols.filled'),
      align: 'right',
      render: (row) => <span className="font-mono">{fmtQty(row.filledQuantity)}</span>,
    },
    {
      key: 'avgFillPrice',
      header: t('cols.fillPrice'),
      align: 'right',
      render: (row) =>
        row.avgFillPrice === null ? dash() : <span className="font-mono">{fmtPriceAuto(row.avgFillPrice)}</span>,
    },
    {
      key: 'fee',
      header: t('cols.fee'),
      align: 'right',
      render: (row) => <span className="font-mono text-xs">{fmtUsd(row.fee)}</span>,
    },
    { key: 'status', header: t('cols.status'), render: (row) => <StatusBadge status={row.status} /> },
    {
      key: 'slippageBps',
      header: t('cols.simSlip'),
      align: 'right',
      render: (row) =>
        row.slippageBps === null ? (
          dash()
        ) : (
          <span className="font-mono text-xs">{`${row.slippageBps.toFixed(2)} bps`}</span>
        ),
    },
    {
      key: 'latencyMs',
      header: t('cols.latency'),
      align: 'right',
      render: (row) =>
        row.latencyMs === null ? dash() : <span className="font-mono text-xs">{`${row.latencyMs} ms`}</span>,
    },
  ];
}

function Alert({ children }: { children: ReactNode }) {
  return (
    <p className="text-xs" style={{ color: 'var(--color-red)' }} role="alert">
      {children}
    </p>
  );
}

export function PaperMonitorPage() {
  const { t } = useTranslation('trading');
  const [tab, setTab] = useState<'positions' | 'orders'>('positions');
  const query = useDashboardPaper();
  const isLoading = query.isPending;

  const positionColumns = useMemo(() => buildPositionColumns(t), [t]);
  const orderColumns = useMemo(() => buildOrderColumns(t), [t]);

  const positionsPart = query.data?.positions;
  const ordersPart = query.data?.orders;
  const positionsError = isDownstreamError(positionsPart) ? positionsPart.error : null;
  const ordersError = isDownstreamError(ordersPart) ? ordersPart.error : null;

  const positions = useMemo(
    () => (positionsPart && !isDownstreamError(positionsPart) ? openPaperPositions(positionsPart) : []),
    [positionsPart],
  );
  const orders = useMemo(
    () => (ordersPart && !isDownstreamError(ordersPart) ? paperOrderRows(ordersPart.orders) : []),
    [ordersPart],
  );
  const orderTotal = ordersPart && !isDownstreamError(ordersPart) ? ordersPart.total : null;
  const stats = paperStats(positions, orders);
  const positionsKnown = positionsPart !== undefined && positionsError === null;

  return (
    <div className="page-grid">
      <SectionHeader title={t('paper.title')} subtitle={t('paper.subtitle')} actions={<ResetPaperAccount />} />

      {query.isError && <Alert>{query.error.message}</Alert>}
      {positionsError !== null && <Alert>{t('paper.positionsUnavailable', { error: positionsError })}</Alert>}
      {ordersError !== null && <Alert>{t('paper.ordersUnavailable', { error: ordersError })}</Alert>}

      <div className="kpi-row">
        <MetricCard
          label={t('paper.openPositions')}
          value={positionsKnown ? stats.openPositions : DASH}
          loading={isLoading}
        />
        <MetricCard
          label={t('kpi.unrealizedPnl')}
          value={positionsKnown ? fmtUsd(stats.unrealizedPnl) : DASH}
          variant={!positionsKnown ? 'default' : stats.unrealizedPnl >= 0 ? 'success' : 'danger'}
          loading={isLoading}
        />
        <MetricCard label={t('paper.paperOrders')} value={orderTotal ?? DASH} loading={isLoading} />
        <MetricCard
          label={t('paper.avgSlippage')}
          value={stats.avgSlippageBps === null ? DASH : stats.avgSlippageBps.toFixed(2)}
          suffix={stats.avgSlippageBps === null ? undefined : 'bps'}
          loading={isLoading}
        />
      </div>

      <div className="tabs">
        <button
          className={`tabs__tab ${tab === 'positions' ? 'tabs__tab--active' : ''}`}
          onClick={() => setTab('positions')}
        >
          {t('paper.tabPositions', { n: positions.length })}
        </button>
        <button className={`tabs__tab ${tab === 'orders' ? 'tabs__tab--active' : ''}`} onClick={() => setTab('orders')}>
          {t('paper.tabOrders', { n: orders.length })}
        </button>
      </div>

      {tab === 'positions' && (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <DataTable
            columns={positionColumns}
            data={positions}
            keyExtractor={(r) => r.id}
            loading={isLoading}
            compact
            stickyHeader
            emptyMessage={t('paper.emptyPositions')}
          />
        </div>
      )}

      {tab === 'orders' && (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          {orderTotal !== null && orderTotal > 0 && (
            <div style={{ padding: '16px 16px 0' }}>
              <p className="text-xs text-secondary">
                {t('paper.ordersHint', { n: Math.min(orders.length, PAPER_ORDER_LIMIT), total: orderTotal })}
              </p>
            </div>
          )}
          <DataTable
            columns={orderColumns}
            data={orders}
            keyExtractor={(r) => r.key}
            loading={isLoading}
            compact
            stickyHeader
            maxHeight="500px"
            emptyMessage={t('paper.emptyOrders')}
          />
        </div>
      )}
    </div>
  );
}
