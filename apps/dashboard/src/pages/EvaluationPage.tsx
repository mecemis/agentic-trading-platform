// Evaluation: completed backtest runs and their headline metrics, from
// backtest-engine's /ops/backtest/results (via the gateway ops proxy).
import { useMemo } from 'react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, DataTable, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import { EVALUATION_RUN_LIMIT, useBacktestRunSummaries } from '@/hooks/useOps';
import { evaluationRows, evaluationStats } from '@/lib/evaluation';
import type { EvaluationRow } from '@/lib/evaluation';
import { fmtDate, fmtDateTime, fmtPct, fmtUsd } from '@/lib/format';

const DASH = '—';
const GOOD_SHARPE = 1.5;
const OK_SHARPE = 1;
const DRAWDOWN_WARNING_PCT = 10;

type Tr = TFunction<['strategy', 'common']>;

function sharpeTone(value: number): string {
  if (value > GOOD_SHARPE) return 'text-green';
  if (value > OK_SHARPE) return 'text-yellow';
  return 'text-red';
}

function metric(value: number | null, render: (v: number) => ReactNode): ReactNode {
  return value === null ? <span className="text-secondary">{DASH}</span> : render(value);
}

function buildColumns(t: Tr): ReadonlyArray<Column<EvaluationRow>> {
  return [
    {
      key: 'strategy',
      header: t('evaluation.colStrategy'),
      sortable: true,
      render: (row) => (
        <span className="flex items-center gap-2">
          <span>{row.strategy}</span>
          {row.isResearch && <span className="text-yellow text-xs">{t('evaluation.research')}</span>}
        </span>
      ),
    },
    { key: 'market', header: t('evaluation.colMarket'), sortable: true },
    {
      key: 'start',
      header: t('evaluation.colPeriod'),
      render: (row) => <span className="font-mono text-xs">{`${fmtDate(row.start)} — ${fmtDate(row.end)}`}</span>,
    },
    { key: 'trades', header: t('evaluation.colTrades'), align: 'right', sortable: true },
    {
      key: 'winRatePct',
      header: t('evaluation.colWinRate'),
      align: 'right',
      sortable: true,
      render: (row) =>
        metric(row.winRatePct, (v) => <span className={`font-mono ${v > 50 ? 'text-green' : 'text-red'}`}>{fmtPct(v, 1)}</span>),
    },
    {
      key: 'sharpe',
      header: t('evaluation.colSharpe'),
      align: 'right',
      sortable: true,
      render: (row) => metric(row.sharpe, (v) => <span className={`font-mono ${sharpeTone(v)}`}>{v.toFixed(2)}</span>),
    },
    {
      key: 'maxDrawdownPct',
      header: t('evaluation.colMaxDd'),
      align: 'right',
      render: (row) =>
        metric(row.maxDrawdownPct, (v) => (
          <span className={`font-mono ${v > DRAWDOWN_WARNING_PCT ? 'text-red' : 'text-secondary'}`}>{fmtPct(v, 1)}</span>
        )),
    },
    {
      key: 'profitFactor',
      header: t('evaluation.colProfitFactor'),
      align: 'right',
      render: (row) => metric(row.profitFactor, (v) => <span className="font-mono">{v.toFixed(2)}</span>),
    },
    {
      key: 'returnPct',
      header: t('evaluation.colReturn'),
      align: 'right',
      sortable: true,
      render: (row) =>
        metric(row.returnPct, (v) => (
          <span className={`font-mono ${v >= 0 ? 'text-green' : 'text-red'}`}>{fmtPct(v, 2, { signed: true })}</span>
        )),
    },
    {
      key: 'netPnl',
      header: t('evaluation.colNetPnl'),
      align: 'right',
      sortable: true,
      render: (row) => (
        <span className={`font-mono font-semibold ${row.netPnl >= 0 ? 'text-green' : 'text-red'}`}>{fmtUsd(row.netPnl)}</span>
      ),
    },
    {
      key: 'completedAt',
      header: t('evaluation.colCompleted'),
      sortable: true,
      render: (row) => <span className="font-mono text-xs">{fmtDateTime(row.completedAt)}</span>,
    },
  ];
}

export function EvaluationPage() {
  const { t } = useTranslation(['strategy', 'common']);
  const query = useBacktestRunSummaries();
  const isLoading = query.isPending;

  const columns = useMemo(() => buildColumns(t), [t]);
  const rows = useMemo(() => (query.data ? evaluationRows(query.data.runs) : []), [query.data]);
  const stats = evaluationStats(rows);
  const known = query.data !== undefined;

  return (
    <div className="page-grid">
      <SectionHeader title={t('evaluation.title')} subtitle={t('evaluation.subtitle')} />

      {query.isError && (
        <p className="text-xs" style={{ color: 'var(--color-red)' }} role="alert">
          {query.error.message}
        </p>
      )}

      <div className="kpi-row">
        <MetricCard label={t('evaluation.completedRuns')} value={known ? stats.runs : DASH} loading={isLoading} />
        <MetricCard
          label={t('evaluation.avgSharpe')}
          value={stats.avgSharpe === null ? DASH : stats.avgSharpe.toFixed(2)}
          variant={
            stats.avgSharpe === null
              ? 'default'
              : stats.avgSharpe > GOOD_SHARPE
                ? 'success'
                : stats.avgSharpe > OK_SHARPE
                  ? 'warning'
                  : 'danger'
          }
          loading={isLoading}
        />
        <MetricCard
          label={t('evaluation.avgWinRate')}
          value={stats.avgWinRatePct === null ? DASH : stats.avgWinRatePct.toFixed(1)}
          suffix={stats.avgWinRatePct === null ? undefined : '%'}
          loading={isLoading}
        />
        <MetricCard
          label={t('evaluation.profitableRuns')}
          value={known ? t('evaluation.profitableValue', { n: stats.profitable, total: stats.runs }) : DASH}
          loading={isLoading}
        />
      </div>

      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px 16px 0' }}>
          <span className="text-sm font-semibold text-secondary">{t('evaluation.backtestResults')}</span>
          <p className="text-xs text-secondary">{t('evaluation.resultsHint', { n: EVALUATION_RUN_LIMIT })}</p>
        </div>
        <DataTable
          columns={columns}
          data={rows}
          keyExtractor={(r) => r.jobId}
          loading={isLoading}
          emptyMessage={query.isError ? t('common:overview.unavailable') : t('evaluation.empty')}
          compact
          stickyHeader
        />
      </div>
    </div>
  );
}
