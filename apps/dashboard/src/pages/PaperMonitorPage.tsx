import { useState, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import type { Position, Order } from '@/types';
import { mockPositions, mockOrders } from '@/mocks/data';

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
  { key: 'quantity', header: t('cols.qty'), align: 'right' },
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
    header: t('cols.unrealizedPnlShort'),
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

function buildOrderColumns(t: TFunction<'trading'>): ReadonlyArray<Column<Order>> {
  return [
  {
    key: 'createdAt',
    header: t('cols.time'),
    sortable: true,
    render: (row) => new Date(row.createdAt).toLocaleTimeString(),
  },
  { key: 'symbol', header: t('cols.symbol') },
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
    key: 'status',
    header: t('cols.status'),
    render: (row) => <StatusBadge status={row.status} />,
  },
  {
    key: 'slippageBps',
    header: t('cols.simSlip'),
    align: 'right',
    render: (row) => (
      <span className="font-mono text-xs">
        {row.slippageBps != null ? `${row.slippageBps.toFixed(2)} bps` : '\u2014'}
      </span>
    ),
  },
  ];
}

export function PaperMonitorPage() {
  const { t } = useTranslation('trading');
  const [tab, setTab] = useState<'positions' | 'orders'>('positions');
  const positionColumns = useMemo(() => buildPositionColumns(t), [t]);
  const orderColumns = useMemo(() => buildOrderColumns(t), [t]);
  const paperPositions = useMemo(
    () => mockPositions.filter((p) => p.environment === 'paper'),
    [],
  );

  const paperOrders = useMemo(
    () => mockOrders.filter((o) => o.environment === 'paper'),
    [],
  );

  const totalUnrealized = paperPositions.reduce((s, p) => s + p.unrealizedPnl, 0);

  return (
    <div className="page-grid">
      <SectionHeader title={t('paper.title')} subtitle={t('paper.subtitle')} />

      <div className="kpi-row">
        <MetricCard label={t('paper.paperPositions')} value={paperPositions.length} />
        <MetricCard
          label={t('kpi.unrealizedPnl')}
          value={totalUnrealized.toFixed(2)}
          prefix="$"
          variant={totalUnrealized >= 0 ? 'success' : 'danger'}
        />
        <MetricCard label={t('paper.paperOrders')} value={paperOrders.length} />
        <MetricCard
          label={t('paper.environment')}
          value="PAPER"
          variant="warning"
        />
      </div>

      <div className="tabs">
        <button
          className={`tabs__tab ${tab === 'positions' ? 'tabs__tab--active' : ''}`}
          onClick={() => setTab('positions')}
        >
          {t('paper.tabPositions', { n: paperPositions.length })}
        </button>
        <button
          className={`tabs__tab ${tab === 'orders' ? 'tabs__tab--active' : ''}`}
          onClick={() => setTab('orders')}
        >
          {t('paper.tabOrders', { n: paperOrders.length })}
        </button>
      </div>

      {tab === 'positions' && (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <DataTable
            columns={positionColumns}
            data={paperPositions}
            keyExtractor={(r) => r.id}
            compact
            stickyHeader
            emptyMessage={t('paper.emptyPositions')}
          />
        </div>
      )}

      {tab === 'orders' && (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <DataTable
            columns={orderColumns}
            data={paperOrders}
            keyExtractor={(r) => r.id}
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
