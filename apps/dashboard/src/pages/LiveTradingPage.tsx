import { useState, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, FilterBar, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import type { Order, Position } from '@/types';
import { mockPositions, mockOrders, mockPortfolioSnapshot } from '@/mocks/data';

function buildPositionColumns(t: TFunction<'trading'>): ReadonlyArray<Column<Position>> {
  return [
  { key: 'symbol', header: t('cols.symbol'), sortable: true },
  { key: 'strategyId', header: t('cols.strategy'), sortable: true },
  {
    key: 'side',
    header: t('cols.side'),
    render: (row) => (
      <span className={row.side === 'long' ? 'text-green' : 'text-red'}>
        {row.side.toUpperCase()}
      </span>
    ),
  },
  { key: 'quantity', header: t('cols.qty'), align: 'right', sortable: true },
  {
    key: 'avgEntryPrice',
    header: t('cols.entry'),
    align: 'right',
    render: (row) => <span className="font-mono">${row.avgEntryPrice.toLocaleString()}</span>,
  },
  {
    key: 'currentPrice',
    header: t('cols.current'),
    align: 'right',
    render: (row) => <span className="font-mono">${row.currentPrice.toLocaleString()}</span>,
  },
  {
    key: 'unrealizedPnl',
    header: t('cols.unrealizedPnl'),
    align: 'right',
    sortable: true,
    render: (row) => (
      <span className={row.unrealizedPnl >= 0 ? 'text-green' : 'text-red'}>
        ${row.unrealizedPnl.toFixed(2)}
      </span>
    ),
  },
  {
    key: 'realizedPnl',
    header: t('cols.realizedPnl'),
    align: 'right',
    render: (row) => (
      <span className={row.realizedPnl >= 0 ? 'text-green' : 'text-red'}>
        ${row.realizedPnl.toFixed(2)}
      </span>
    ),
  },
  ];
}

function buildOrderColumns(t: TFunction<'trading'>): ReadonlyArray<Column<Order>> {
  return [
  {
    key: 'createdAt',
    header: t('cols.time'),
    sortable: true,
    render: (row) => new Date(row.createdAt).toLocaleTimeString(),
  },
  { key: 'symbol', header: t('cols.symbol'), sortable: true },
  {
    key: 'side',
    header: t('cols.side'),
    render: (row) => (
      <span className={row.side === 'buy' ? 'text-green' : 'text-red'}>
        {row.side.toUpperCase()}
      </span>
    ),
  },
  { key: 'orderType', header: t('cols.type') },
  { key: 'quantity', header: t('cols.qty'), align: 'right' },
  {
    key: 'avgFillPrice',
    header: t('cols.fillPrice'),
    align: 'right',
    render: (row) => (
      <span className="font-mono">
        {row.avgFillPrice != null ? `$${row.avgFillPrice.toLocaleString()}` : '\u2014'}
      </span>
    ),
  },
  {
    key: 'status',
    header: t('cols.status'),
    render: (row) => <StatusBadge status={row.status} />,
  },
  {
    key: 'slippageBps',
    header: t('cols.slippage'),
    align: 'right',
    render: (row) => (
      <span className="font-mono">
        {row.slippageBps != null ? `${row.slippageBps.toFixed(2)} bps` : '\u2014'}
      </span>
    ),
  },
  {
    key: 'latencyMs',
    header: t('cols.latency'),
    align: 'right',
    render: (row) => <span className="font-mono">{row.latencyMs}ms</span>,
  },
  ];
}

export function LiveTradingPage() {
  const { t } = useTranslation('trading');
  const [filters, setFilters] = useState<Record<string, string>>({ symbol: '', status: '' });
  const positionColumns = useMemo(() => buildPositionColumns(t), [t]);
  const orderColumns = useMemo(() => buildOrderColumns(t), [t]);
  const snap = mockPortfolioSnapshot;

  const filteredOrders = useMemo(() => {
    let result = [...mockOrders];
    if (filters.symbol) result = result.filter((o) => o.symbol === filters.symbol);
    if (filters.status) result = result.filter((o) => o.status === filters.status);
    return result;
  }, [filters]);

  const symbols = useMemo(
    () => [...new Set(mockOrders.map((o) => o.symbol))].sort(),
    [],
  );

  return (
    <div className="page-grid">
      <SectionHeader title={t('live.title')} subtitle={t('live.subtitle')} />

      <div className="kpi-row">
        <MetricCard
          label={t('live.grossExposure')}
          value={snap.grossExposure.toLocaleString('en-US', { maximumFractionDigits: 0 })}
          prefix="$"
        />
        <MetricCard
          label={t('live.netExposure')}
          value={snap.netExposure.toLocaleString('en-US', { maximumFractionDigits: 0 })}
          prefix="$"
        />
        <MetricCard
          label={t('live.openPositions')}
          value={mockPositions.length}
        />
        <MetricCard
          label={t('live.pendingOrders')}
          value={mockOrders.filter((o) => o.status === 'pending').length}
          variant={mockOrders.filter((o) => o.status === 'pending').length > 5 ? 'warning' : 'default'}
        />
        <MetricCard
          label={t('live.todayRealized')}
          value={snap.realizedPnlToday.toFixed(2)}
          prefix="$"
          variant={snap.realizedPnlToday >= 0 ? 'success' : 'danger'}
        />
      </div>

      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px 16px 0' }}>
          <span className="text-sm font-semibold text-secondary">{t('live.activePositions')}</span>
        </div>
        <DataTable
          columns={positionColumns}
          data={mockPositions}
          keyExtractor={(r) => r.id}
          compact
          stickyHeader
        />
      </div>

      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px' }}>
          <div className="flex items-center justify-between" style={{ marginBottom: '12px' }}>
            <span className="text-sm font-semibold text-secondary">{t('live.orderHistory')}</span>
          </div>
          <FilterBar
            filters={[
              {
                key: 'symbol',
                label: t('cols.symbol'),
                options: symbols.map((s) => ({ value: s, label: s })),
              },
              {
                key: 'status',
                label: t('cols.status'),
                options: [
                  { value: 'filled', label: t('live.statusFilled') },
                  { value: 'pending', label: t('live.statusPending') },
                  { value: 'cancelled', label: t('live.statusCancelled') },
                  { value: 'rejected', label: t('live.statusRejected') },
                  { value: 'partial', label: t('live.statusPartial') },
                ],
              },
            ]}
            values={filters}
            onChange={(key, value) => setFilters((prev) => ({ ...prev, [key]: value }))}
            onReset={() => setFilters({ symbol: '', status: '' })}
          />
        </div>
        <DataTable
          columns={orderColumns}
          data={filteredOrders}
          keyExtractor={(r) => r.id}
          compact
          stickyHeader
          maxHeight="400px"
        />
      </div>
    </div>
  );
}
