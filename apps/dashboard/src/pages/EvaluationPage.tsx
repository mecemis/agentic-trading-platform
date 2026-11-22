import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, DataTable, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import type { BacktestResult } from '@/types';
import { mockBacktestResults } from '@/mocks/data';
import { fmtDate } from '@/lib/format';

function buildBacktestColumns(t: TFunction<'strategy'>): ReadonlyArray<Column<BacktestResult>> {
  return [
    { key: 'strategyId', header: t('evaluation.colStrategy'), sortable: true },
    {
      key: 'periodStart',
      header: t('evaluation.colPeriod'),
      render: (row) => (
        <span className="font-mono text-xs">{fmtDate(row.periodStart)} — {fmtDate(row.periodEnd)}</span>
      ),
    },
    { key: 'totalTrades', header: t('evaluation.colTrades'), align: 'right', sortable: true },
    {
      key: 'winRate',
      header: t('evaluation.colWinRate'),
      align: 'right',
      sortable: true,
      render: (row) => (
        <span className={`font-mono ${row.winRate > 0.5 ? 'text-green' : 'text-red'}`}>
          {(row.winRate * 100).toFixed(1)}%
        </span>
      ),
    },
    {
      key: 'sharpeRatio',
      header: t('evaluation.colSharpe'),
      align: 'right',
      sortable: true,
      render: (row) => (
        <span className={`font-mono ${row.sharpeRatio > 1.5 ? 'text-green' : row.sharpeRatio > 1 ? 'text-yellow' : 'text-red'}`}>
          {row.sharpeRatio.toFixed(2)}
        </span>
      ),
    },
    {
      key: 'maxDrawdown',
      header: t('evaluation.colMaxDd'),
      align: 'right',
      render: (row) => (
        <span className={`font-mono ${row.maxDrawdown > 0.1 ? 'text-red' : 'text-secondary'}`}>
          {(row.maxDrawdown * 100).toFixed(1)}%
        </span>
      ),
    },
    {
      key: 'profitFactor',
      header: t('evaluation.colProfitFactor'),
      align: 'right',
      render: (row) => <span className="font-mono">{row.profitFactor.toFixed(2)}</span>,
    },
    {
      key: 'totalPnl',
      header: t('evaluation.colTotalPnl'),
      align: 'right',
      sortable: true,
      render: (row) => (
        <span className={`font-mono font-semibold ${row.totalPnl >= 0 ? 'text-green' : 'text-red'}`}>
          ${row.totalPnl.toLocaleString('en-US')}
        </span>
      ),
    },
  ];
}

export function EvaluationPage() {
  const { t } = useTranslation('strategy');
  const backtestColumns = useMemo(() => buildBacktestColumns(t), [t]);
  const avgSharpe = mockBacktestResults.reduce((s, r) => s + r.sharpeRatio, 0) / mockBacktestResults.length;
  const avgWinRate = mockBacktestResults.reduce((s, r) => s + r.winRate, 0) / mockBacktestResults.length;
  const totalPnl = mockBacktestResults.reduce((s, r) => s + r.totalPnl, 0);

  return (
    <div className="page-grid">
      <SectionHeader title={t('evaluation.title')} subtitle={t('evaluation.subtitle')} />

      <div className="kpi-row">
        <MetricCard label={t('evaluation.strategiesEvaluated')} value={mockBacktestResults.length} />
        <MetricCard
          label={t('evaluation.avgSharpe')}
          value={avgSharpe.toFixed(2)}
          variant={avgSharpe > 1.5 ? 'success' : avgSharpe > 1 ? 'warning' : 'danger'}
        />
        <MetricCard
          label={t('evaluation.avgWinRate')}
          value={(avgWinRate * 100).toFixed(1)}
          suffix="%"
          variant={avgWinRate > 0.55 ? 'success' : 'default'}
        />
        <MetricCard
          label={t('evaluation.combinedBacktestPnl')}
          value={totalPnl.toLocaleString('en-US')}
          prefix="$"
          variant={totalPnl >= 0 ? 'success' : 'danger'}
        />
      </div>

      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px 16px 0' }}>
          <span className="text-sm font-semibold text-secondary">{t('evaluation.backtestResults')}</span>
        </div>
        <DataTable
          columns={backtestColumns}
          data={mockBacktestResults}
          keyExtractor={(r) => r.id}
          compact
          stickyHeader
        />
      </div>
    </div>
  );
}
