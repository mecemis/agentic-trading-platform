import { useState, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, FilterBar, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import type { Strategy, BacktestResult } from '@/types';
import { mockStrategies, mockBacktestResults, mockPnlAttribution } from '@/mocks/data';
import { fmtDate } from '@/lib/format';

const STAGE_ORDER = ['proposed', 'sandbox', 'shadow', 'paper_trial', 'approved', 'live', 'suspended', 'retired'] as const;

function buildStrategyColumns(t: TFunction<'strategy'>): ReadonlyArray<Column<Strategy>> {
  return [
    { key: 'name', header: t('registry.colName'), sortable: true },
    { key: 'family', header: t('registry.colFamily'), sortable: true },
    {
      key: 'version',
      header: t('registry.colVersion'),
      render: (row) => (
        <span className="font-mono">v{row.versionMajor}.{row.versionMinor}.{row.versionPatch}</span>
      ),
    },
    {
      key: 'currentStage',
      header: t('registry.colStage'),
      sortable: true,
      render: (row) => <StatusBadge status={row.currentStage} />,
    },
    {
      key: 'symbols',
      header: t('registry.colSymbols'),
      render: (row) => row.symbols.join(', '),
    },
    {
      key: 'maxAllocationPct',
      header: t('registry.colMaxAlloc'),
      align: 'right',
      render: (row) => <span className="font-mono">{row.maxAllocationPct}%</span>,
    },
    {
      key: 'isActive',
      header: t('registry.colActive'),
      align: 'center',
      render: (row) => (
        <span className={row.isActive ? 'text-green' : 'text-red'}>
          {row.isActive ? t('registry.yes') : t('registry.no')}
        </span>
      ),
    },
  ];
}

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
      header: t('evaluation.colPf'),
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

export function StrategiesPage() {
  const { t } = useTranslation('strategy');
  const [filters, setFilters] = useState<Record<string, string>>({ family: '', stage: '' });
  const [tab, setTab] = useState<'registry' | 'backtests'>('registry');

  const strategyColumns = useMemo(() => buildStrategyColumns(t), [t]);
  const backtestColumns = useMemo(() => buildBacktestColumns(t), [t]);

  const filteredStrategies = useMemo(() => {
    let result = [...mockStrategies];
    if (filters.family) result = result.filter((s) => s.family === filters.family);
    if (filters.stage) result = result.filter((s) => s.currentStage === filters.stage);
    return result;
  }, [filters]);

  const liveCount = mockStrategies.filter((s) => s.currentStage === 'live').length;
  const trialCount = mockStrategies.filter((s) => s.currentStage === 'paper_trial' || s.currentStage === 'shadow').length;

  const livePnl = useMemo(() => {
    return mockPnlAttribution.byStrategy.reduce((sum, s) => sum + s.total, 0);
  }, []);

  return (
    <div className="page-grid">
      <SectionHeader title={t('registry.title')} subtitle={t('registry.subtitle')} />

      <div className="kpi-row">
        <MetricCard label={t('registry.totalStrategies')} value={mockStrategies.length} />
        <MetricCard label={t('registry.live')} value={liveCount} variant="success" />
        <MetricCard label={t('registry.inTrial')} value={trialCount} variant="warning" />
        <MetricCard
          label={t('registry.combinedPnl')}
          value={livePnl.toFixed(2)}
          prefix="$"
          variant={livePnl >= 0 ? 'success' : 'danger'}
        />
      </div>

      {/* Promotion Pipeline */}
      <div className="card">
        <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 12 }}>
          {t('registry.promotionPipeline')}
        </span>
        <div className="flex gap-2" style={{ overflowX: 'auto' }}>
          {STAGE_ORDER.map((stage) => {
            const count = mockStrategies.filter((s) => s.currentStage === stage).length;
            return (
              <div key={stage} className="flex flex-col items-center gap-1" style={{ minWidth: 90 }}>
                <StatusBadge status={stage} />
                <span className="font-mono text-lg font-bold text-primary">{count}</span>
              </div>
            );
          })}
        </div>
      </div>

      {/* Tabs */}
      <div className="tabs">
        <button
          className={`tabs__tab ${tab === 'registry' ? 'tabs__tab--active' : ''}`}
          onClick={() => setTab('registry')}
        >
          {t('registry.tabRegistry')}
        </button>
        <button
          className={`tabs__tab ${tab === 'backtests' ? 'tabs__tab--active' : ''}`}
          onClick={() => setTab('backtests')}
        >
          {t('registry.tabBacktests')}
        </button>
      </div>

      {tab === 'registry' && (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{ padding: '16px' }}>
            <FilterBar
              filters={[
                {
                  key: 'family',
                  label: t('registry.filterFamily'),
                  options: [
                    { value: 'momentum', label: t('registry.famMomentum') },
                    { value: 'mean_reversion', label: t('registry.famMeanReversion') },
                    { value: 'breakout', label: t('registry.famBreakout') },
                    { value: 'trend_following', label: t('registry.famTrendFollowing') },
                  ],
                },
                {
                  key: 'stage',
                  label: t('registry.filterStage'),
                  options: STAGE_ORDER.map((s) => ({ value: s, label: s.replace('_', ' ') })),
                },
              ]}
              values={filters}
              onChange={(key, value) => setFilters((prev) => ({ ...prev, [key]: value }))}
              onReset={() => setFilters({ family: '', stage: '' })}
            />
          </div>
          <DataTable
            columns={strategyColumns}
            data={filteredStrategies}
            keyExtractor={(r) => r.id}
            compact
            stickyHeader
          />
        </div>
      )}

      {tab === 'backtests' && (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <DataTable
            columns={backtestColumns}
            data={mockBacktestResults}
            keyExtractor={(r) => r.id}
            compact
            stickyHeader
          />
        </div>
      )}
    </div>
  );
}
