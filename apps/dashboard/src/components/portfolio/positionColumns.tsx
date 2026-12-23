// The columns of an open-positions table, each row with its Close button:
// the paper monitor and the portfolio page show the same table.
import type { ReactNode } from 'react';
import type { TFunction } from 'i18next';
import type { Column } from '@/components/ui';
import type { Position } from '@/types';
import { fmtDateTime, fmtPriceAuto, fmtQty, fmtUsd } from '@/lib/format';
import { ClosePosition } from './ClosePosition';

const DASH = '—';

function dash(): ReactNode {
  return <span className="text-secondary">{DASH}</span>;
}

function sideCell(side: string): ReactNode {
  return <span className={side === 'long' ? 'text-green' : 'text-red'}>{side.toUpperCase()}</span>;
}

/** Columns of an open-positions table; the last one closes the position by hand. */
export function buildPositionColumns(t: TFunction<'trading'>): ReadonlyArray<Column<Position>> {
  return [
    { key: 'symbol', header: t('cols.symbol'), sortable: true },
    { key: 'strategyId', header: t('cols.strategy'), sortable: true },
    { key: 'side', header: t('cols.side'), render: (row) => sideCell(row.side) },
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
