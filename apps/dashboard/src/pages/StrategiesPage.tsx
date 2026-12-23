import { useState, useMemo } from 'react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, FilterBar, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import { isDownstreamError } from '@/types/overview';
import type { DownstreamError } from '@/types/overview';
import { STRATEGY_STAGES } from '@/types/strategies';
import type { StrategyStage } from '@/types/strategies';
import type { BacktestJob } from '@/types/ops';
import { useDashboardStrategies } from '@/hooks/useDashboardOverview';
import { useBacktestJobs } from '@/hooks/useOps';
import { combinedPnl, familyOptions, filterStrategies, stageCounts, strategyRows } from '@/lib/strategies';
import type { StrategyFilters, StrategyRow } from '@/lib/strategies';
import { fmtDate, fmtUsd } from '@/lib/format';
import { DescribeStrategy } from '@/components/strategies/DescribeStrategy';
import { NewStrategyForm } from '@/components/strategies/NewStrategyForm';
import type { CreatedStrategy } from '@/components/strategies/NewStrategyForm';
import { PauseStrategy } from '@/components/strategies/PauseStrategy';
import { PromotionPanel } from '@/components/strategies/PromotionPanel';

// The platform is paper-only; PnL contributions come from the paper book.
const ENVIRONMENT = 'paper';
const DASH = '—';
const NO_FILTERS: StrategyFilters = { family: '', stage: '' };
/** The path to paper trading; every other stage shows only while a strategy is at it. */
const PATH_STAGES: ReadonlySet<StrategyStage> = new Set(['proposed', 'backtested', 'approved', 'retired']);

type Tr = TFunction<['strategy', 'common']>;

function known<T>(value: T | DownstreamError | undefined): T | null {
  return value === undefined || isDownstreamError(value) ? null : value;
}

function signedUsd(value: number | null): ReactNode {
  if (value === null) return <span className="text-secondary">{DASH}</span>;
  return <span className={`font-mono ${value >= 0 ? 'text-green' : 'text-red'}`}>{fmtUsd(value)}</span>;
}

function buildStrategyColumns(t: Tr): ReadonlyArray<Column<StrategyRow>> {
  return [
    {
      key: 'name',
      header: t('registry.colName'),
      sortable: true,
      render: (row) =>
        row.draftedBy === null && !row.gatesSkipped ? (
          row.name
        ) : (
          <span>
            {row.name}
            {row.draftedBy !== null && (
              <span className="text-xs text-muted" style={{ display: 'block' }} title={row.description ?? undefined}>
                {t('describe.marker', { model: row.draftedBy })}
              </span>
            )}
            {row.gatesSkipped && (
              <span className="text-xs text-yellow" style={{ display: 'block' }}>
                {t('registry.gatesSkipped')}
              </span>
            )}
          </span>
        ),
    },
    { key: 'family', header: t('registry.colFamily'), sortable: true },
    {
      key: 'version',
      header: t('registry.colVersion'),
      render: (row) => <span className="font-mono">{row.version}</span>,
    },
    {
      key: 'stage',
      header: t('registry.colStage'),
      sortable: true,
      render: (row) => <StatusBadge status={row.stage} />,
    },
    {
      key: 'control',
      header: t('registry.colControl'),
      render: (row) =>
        row.stage === 'approved' ? <PauseStrategy strategyId={row.strategyId} active={row.isActive} inline /> : null,
    },
    { key: 'symbols', header: t('registry.colSymbols') },
    {
      key: 'maxAllocationPct',
      header: t('registry.colMaxAlloc'),
      align: 'right',
      render: (row) => <span className="font-mono">{row.maxAllocationPct}%</span>,
    },
    { key: 'pnl', header: t('registry.colPnl'), align: 'right', sortable: true, render: (row) => signedUsd(row.pnl) },
    {
      key: 'isActive',
      header: t('registry.colActive'),
      align: 'center',
      render: (row) => {
        if (row.isActive) return <span className="text-green">{t('registry.yes')}</span>;
        const label = row.deactivationReason
          ? t('registry.noWithReason', { reason: row.deactivationReason })
          : t('registry.no');
        return <span className="text-red">{label}</span>;
      },
    },
  ];
}

function buildBacktestColumns(t: Tr): ReadonlyArray<Column<BacktestJob>> {
  return [
    {
      key: 'strategy_id',
      header: t('registry.colStrategy'),
      sortable: true,
      render: (row) => row.strategy_id ?? row.strategy_family,
    },
    { key: 'symbol', header: t('registry.colSymbol'), sortable: true },
    { key: 'interval', header: t('registry.colInterval') },
    {
      key: 'start',
      header: t('registry.colPeriod'),
      render: (row) => <span className="font-mono text-xs">{`${fmtDate(row.start)} — ${fmtDate(row.end)}`}</span>,
    },
    { key: 'status', header: t('registry.colStatus'), render: (row) => <StatusBadge status={row.status} /> },
    {
      key: 'progress_pct',
      header: t('registry.colProgress'),
      align: 'right',
      render: (row) => <span className="font-mono">{`${Math.round(row.progress_pct)}%`}</span>,
    },
    { key: 'requested_by', header: t('registry.colRequestedBy') },
  ];
}

/** The backtest page, with the new strategy, its market and interval picked. */
function backtestHref(created: CreatedStrategy): string {
  const query = new URLSearchParams({
    strategy: created.strategyId,
    symbol: created.symbol,
    interval: created.interval,
  });
  return `/markets/backtest?${query.toString()}`;
}

function TabButton(props: { readonly active: boolean; readonly onClick: () => void; readonly children: ReactNode }) {
  return (
    <button className={`tabs__tab ${props.active ? 'tabs__tab--active' : ''}`} onClick={props.onClick}>
      {props.children}
    </button>
  );
}

export function StrategiesPage() {
  const { t } = useTranslation(['strategy', 'common']);
  const [filters, setFilters] = useState<StrategyFilters>(NO_FILTERS);
  const [tab, setTab] = useState<'registry' | 'backtests'>('registry');
  const [formOpen, setFormOpen] = useState(false);
  const [describeOpen, setDescribeOpen] = useState(false);
  const [created, setCreated] = useState<CreatedStrategy | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  const query = useDashboardStrategies(ENVIRONMENT);
  const backtests = useBacktestJobs();
  const data = query.data;
  const isLoading = query.isPending;

  const strategyColumns = useMemo(() => buildStrategyColumns(t), [t]);
  const backtestColumns = useMemo(() => buildBacktestColumns(t), [t]);

  const registry = known(data?.strategies);
  const analytics = known(data?.analytics);
  const skipped = known(data?.gates_skipped);
  const rows = useMemo(
    () => (registry ? strategyRows(registry.items, analytics, new Set(skipped?.strategy_ids ?? [])) : []),
    [registry, analytics, skipped],
  );
  const counts = stageCounts(rows);
  const visibleRows = filterStrategies(rows, filters);

  const unavailable = t('common:overview.unavailable');
  const registryEmpty = data !== undefined && registry === null ? unavailable : t('registry.noStrategies');
  const backtestsEmpty = backtests.isError ? unavailable : t('registry.noBacktests');
  const pipelineStages = STRATEGY_STAGES.filter((stage) => PATH_STAGES.has(stage) || counts[stage] > 0);
  const pnl = analytics ? combinedPnl(analytics) : null;

  return (
    <div className="page-grid">
      <SectionHeader
        title={t('registry.title')}
        subtitle={t('registry.subtitle')}
        actions={
          <div className="flex gap-2">
            <button
              type="button"
              className="backtest-run"
              onClick={() => {
                setDescribeOpen((open) => !open);
                setFormOpen(false);
                setCreated(null);
              }}
            >
              {describeOpen ? t('registry.closeForm') : t('describe.title')}
            </button>
            <button
              type="button"
              className="backtest-run"
              onClick={() => {
                setFormOpen((open) => !open);
                setDescribeOpen(false);
                setCreated(null);
              }}
            >
              {formOpen ? t('registry.closeForm') : t('registry.newStrategy')}
            </button>
          </div>
        }
      />

      {formOpen && (
        <NewStrategyForm
          onCreated={(next) => {
            setCreated(next);
            setFormOpen(false);
          }}
        />
      )}
      {describeOpen && (
        <DescribeStrategy
          onCreated={(next) => {
            setCreated(next);
            setDescribeOpen(false);
          }}
        />
      )}
      {created && (
        <div className="card new-strategy__created" role="status">
          <span>{t('registry.created', { id: created.strategyId })}</span>
          <a className="backtest-run" href={backtestHref(created)}>
            {t('registry.backtestIt')}
          </a>
        </div>
      )}

      {query.isError && (
        <p className="text-xs" style={{ color: 'var(--color-red)' }} role="alert">
          {query.error.message}
        </p>
      )}

      <div className="kpi-row">
        <MetricCard
          label={t('registry.totalStrategies')}
          value={registry ? registry.total : DASH}
          loading={isLoading}
        />
        <MetricCard
          label={t('registry.live')}
          value={registry ? counts.live : DASH}
          variant={registry ? 'success' : 'default'}
          loading={isLoading}
        />
        <MetricCard
          label={t('registry.onPaper')}
          value={registry ? counts.approved : DASH}
          variant={registry ? 'warning' : 'default'}
          loading={isLoading}
        />
        <MetricCard
          label={t('registry.combinedPnl')}
          value={pnl === null ? DASH : fmtUsd(pnl)}
          variant={pnl === null ? 'default' : pnl >= 0 ? 'success' : 'danger'}
          loading={isLoading}
        />
      </div>

      <div className="card">
        <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 12 }}>
          {t('registry.promotionPipeline')}
        </span>
        <div className="flex gap-2" style={{ flexWrap: 'wrap' }}>
          {pipelineStages.map((stage) => (
            <div key={stage} className="flex flex-col items-center gap-1" style={{ minWidth: 90 }}>
              <StatusBadge status={stage} />
              <span className="font-mono text-lg font-bold text-primary">{registry ? counts[stage] : DASH}</span>
            </div>
          ))}
        </div>
      </div>

      {selected && (
        <PromotionPanel
          key={selected}
          strategyId={selected}
          active={registry?.items.find((s) => s.strategy_id === selected)?.is_active ?? true}
          onClose={() => setSelected(null)}
        />
      )}

      <div className="tabs">
        <TabButton active={tab === 'registry'} onClick={() => setTab('registry')}>
          {t('registry.tabRegistry')}
        </TabButton>
        <TabButton active={tab === 'backtests'} onClick={() => setTab('backtests')}>
          {t('registry.tabBacktests')}
        </TabButton>
      </div>

      {tab === 'registry' && (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{ padding: '16px' }}>
            <FilterBar
              filters={[
                {
                  key: 'family',
                  label: t('registry.filterFamily'),
                  options: familyOptions(rows).map((f) => ({ value: f, label: f.replaceAll('_', ' ') })),
                },
                {
                  key: 'stage',
                  label: t('registry.filterStage'),
                  options: STRATEGY_STAGES.map((s) => ({ value: s, label: s.replaceAll('_', ' ') })),
                },
              ]}
              values={filters}
              onChange={(key, value) => setFilters((prev) => ({ ...prev, [key]: value }))}
              onReset={() => setFilters(NO_FILTERS)}
            />
            <p className="text-xs text-secondary">{t('registry.rowHint')}</p>
            {registry && counts.approved === 0 && (
              <p className="text-xs text-secondary">{t('registry.nothingToPause')}</p>
            )}
          </div>
          <DataTable
            columns={strategyColumns}
            data={visibleRows}
            keyExtractor={(r) => r.id}
            onRowClick={(r) => setSelected(r.strategyId)}
            loading={isLoading}
            emptyMessage={registryEmpty}
            compact
            stickyHeader
          />
        </div>
      )}

      {tab === 'backtests' && (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{ padding: '16px 16px 0' }}>
            <p className="text-xs text-secondary">{t('registry.backtestsHint')}</p>
          </div>
          <DataTable
            columns={backtestColumns}
            data={backtests.data?.jobs ?? []}
            keyExtractor={(r) => r.job_id}
            loading={backtests.isPending}
            emptyMessage={backtestsEmpty}
            compact
            stickyHeader
          />
        </div>
      )}
    </div>
  );
}
