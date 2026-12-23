import { useMemo } from 'react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import { isDownstreamError } from '@/types/overview';
import type { DownstreamError } from '@/types/overview';
import { useDashboardRisk } from '@/hooks/useDashboardOverview';
import { decisionStats, evaluationRows, limitRows } from '@/lib/risk';
import type { EvaluationRow, LimitRow } from '@/lib/risk';
import { fmtDateShort, fmtPct, fmtUsd } from '@/lib/format';

// The platform is paper-only; the risk page reads the paper book.
const ENVIRONMENT = 'paper';
const DASH = '—';
const UTILISATION_WARNING_PCT = 70;
const UTILISATION_DANGER_PCT = 90;
const DRAWDOWN_DANGER_PCT = 5;

type Tr = TFunction<['ops', 'trading', 'common']>;

/** How each state-level check names and formats its numbers. */
type LimitLabel = 'risk.metricDailyLoss' | 'risk.metricDrawdown' | 'risk.metricOpenPositions';

const LIMIT_DISPLAY: Readonly<Record<string, { label: LimitLabel; format: (v: number) => string }>> = {
  max_daily_loss: { label: 'risk.metricDailyLoss', format: (v) => fmtUsd(v) },
  max_drawdown: { label: 'risk.metricDrawdown', format: (v) => fmtPct(v, 2) },
  max_concurrent_positions: { label: 'risk.metricOpenPositions', format: (v) => String(Math.round(v)) },
};

function known<T>(value: T | DownstreamError | undefined): T | null {
  return value === undefined || isDownstreamError(value) ? null : value;
}

function utilisationTone(pct: number): 'red' | 'yellow' | 'green' {
  if (pct > UTILISATION_DANGER_PCT) return 'red';
  if (pct > UTILISATION_WARNING_PCT) return 'yellow';
  return 'green';
}

function UtilisationBar({ pct }: { readonly pct: number }): ReactNode {
  const tone = utilisationTone(pct);
  return (
    <div className="flex items-center justify-end gap-2">
      <div style={{ width: 60, height: 6, background: 'var(--bg-elevated)', borderRadius: 3, overflow: 'hidden' }}>
        <div
          style={{ width: `${Math.min(pct, 100)}%`, height: '100%', background: `var(--color-${tone})`, borderRadius: 3 }}
        />
      </div>
      <span className={`font-mono text-${tone}`}>{`${Math.round(pct)}%`}</span>
    </div>
  );
}

function buildLimitColumns(t: Tr): ReadonlyArray<Column<LimitRow>> {
  const show = (row: LimitRow, value: number | null) =>
    value === null ? DASH : (LIMIT_DISPLAY[row.checkName]?.format ?? String)(value);
  return [
    {
      key: 'checkName',
      header: t('risk.colMetric'),
      render: (row) => {
        const display = LIMIT_DISPLAY[row.checkName];
        return display ? t(display.label) : row.checkName;
      },
    },
    {
      key: 'current',
      header: t('risk.colCurrent'),
      align: 'right',
      render: (row) => <span className="font-mono">{show(row, row.current)}</span>,
    },
    {
      key: 'threshold',
      header: t('risk.colLimit'),
      align: 'right',
      render: (row) => <span className="font-mono text-muted">{show(row, row.threshold)}</span>,
    },
    {
      key: 'utilizationPct',
      header: t('risk.colUtilization'),
      align: 'right',
      render: (row) => (row.utilizationPct === null ? DASH : <UtilisationBar pct={row.utilizationPct} />),
    },
  ];
}

function buildEvaluationColumns(t: Tr): ReadonlyArray<Column<EvaluationRow>> {
  return [
    {
      key: 'evaluatedAt',
      header: t('risk.colTime'),
      sortable: true,
      render: (row) => <span className="font-mono text-xs">{fmtDateShort(row.evaluatedAt)}</span>,
    },
    { key: 'symbol', header: t('risk.colSymbol'), sortable: true },
    { key: 'direction', header: t('risk.colDirection') },
    { key: 'strategyId', header: t('trading:cols.strategy') },
    { key: 'verdict', header: t('risk.colVerdict'), render: (row) => <StatusBadge status={row.verdict} /> },
    {
      key: 'passedCount',
      header: t('risk.colPassed'),
      align: 'right',
      render: (row) => <span className="text-green font-mono">{row.passedCount}</span>,
    },
    {
      key: 'failedChecks',
      header: t('risk.colFailedChecks'),
      render: (row) =>
        row.failedChecks.length === 0 ? (
          <span className="text-secondary">{DASH}</span>
        ) : (
          <span className="text-red font-mono text-xs">{row.failedChecks.join(', ')}</span>
        ),
    },
    {
      key: 'traceId',
      header: t('risk.colTrace'),
      render: (row) => <span className="font-mono text-xs text-muted">{row.traceId}</span>,
    },
  ];
}

function approvalVariant(pct: number): 'danger' | 'warning' | 'success' {
  if (pct < 50) return 'danger';
  if (pct < 80) return 'warning';
  return 'success';
}

export function RiskPage() {
  const { t } = useTranslation(['ops', 'trading', 'common']);
  const query = useDashboardRisk(ENVIRONMENT);
  const data = query.data;
  const isLoading = query.isPending;

  const limitColumns = useMemo(() => buildLimitColumns(t), [t]);
  const evaluationColumns = useMemo(() => buildEvaluationColumns(t), [t]);

  const state = known(data?.state);
  const limits = known(data?.limits);
  const evaluations = known(data?.evaluations);
  const limitData = useMemo(() => (limits ? limitRows(limits) : []), [limits]);
  const evaluationData = useMemo(() => (evaluations ? evaluationRows(evaluations.items) : []), [evaluations]);
  const stats = decisionStats(evaluationData);

  const unavailable = t('common:overview.unavailable');
  const emptyOr = (part: unknown, empty?: string) => (data !== undefined && part === null ? unavailable : empty);

  return (
    <div className="page-grid">
      <SectionHeader title={t('risk.title')} subtitle={t('risk.subtitle')} />

      {query.isError && (
        <p className="text-xs" style={{ color: 'var(--color-red)' }} role="alert">
          {query.error.message}
        </p>
      )}

      <div className="kpi-row">
        <MetricCard
          label={t('risk.killSwitch')}
          value={state ? (state.kill_switch_active ? t('risk.killActive') : t('risk.killOff')) : DASH}
          variant={!state ? 'default' : state.kill_switch_active ? 'danger' : 'success'}
          loading={isLoading}
        />
        <MetricCard
          label={t('risk.riskMultiplier')}
          value={state ? `${state.global_risk_multiplier}x` : DASH}
          variant={state && state.global_risk_multiplier < 1 ? 'warning' : 'default'}
          loading={isLoading}
        />
        <MetricCard
          label={t('risk.approvalRate')}
          value={stats.approvalRatePct === null ? DASH : stats.approvalRatePct.toFixed(0)}
          suffix={stats.approvalRatePct === null ? undefined : '%'}
          variant={stats.approvalRatePct === null ? 'default' : approvalVariant(stats.approvalRatePct)}
          loading={isLoading}
        />
        <MetricCard
          label={t('risk.recentRejections')}
          value={evaluations ? stats.rejections : DASH}
          variant={stats.rejections > 3 ? 'danger' : stats.rejections > 0 ? 'warning' : 'default'}
          loading={isLoading}
        />
        <MetricCard
          label={t('risk.dailyPnl')}
          value={state ? fmtUsd(state.daily_pnl) : DASH}
          variant={!state ? 'default' : state.daily_pnl >= 0 ? 'success' : 'danger'}
          loading={isLoading}
        />
        <MetricCard
          label={t('risk.drawdown')}
          value={state ? state.current_drawdown_pct.toFixed(2) : DASH}
          suffix={state ? '%' : undefined}
          variant={state && state.current_drawdown_pct > DRAWDOWN_DANGER_PCT ? 'danger' : 'default'}
          loading={isLoading}
        />
      </div>

      {state?.kill_switch_active && (
        <div className="card" style={{ borderColor: 'var(--color-red)', background: 'var(--color-red-muted)' }}>
          <span className="text-red font-semibold">
            {t('risk.killBanner', { reason: state.kill_switch_reason ?? t('risk.killNoReason') })}
          </span>
        </div>
      )}
      {state?.maintenance_mode && (
        <div className="card" style={{ borderColor: 'var(--color-yellow)', background: 'var(--color-yellow-muted)' }}>
          <span className="text-yellow font-semibold">{t('risk.maintenanceBanner')}</span>
        </div>
      )}

      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px 16px 0' }}>
          <span className="text-sm font-semibold text-secondary">{t('risk.utilizationTitle')}</span>
          <p className="text-xs text-secondary">{t('risk.limitsHint')}</p>
        </div>
        <DataTable
          columns={limitColumns}
          data={limitData}
          keyExtractor={(r) => r.checkName}
          loading={isLoading}
          emptyMessage={emptyOr(limits)}
          compact
        />
      </div>

      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px 16px 0' }}>
          <span className="text-sm font-semibold text-secondary">{t('risk.evaluationsTitle')}</span>
        </div>
        <DataTable
          columns={evaluationColumns}
          data={evaluationData}
          keyExtractor={(r) => r.eventId}
          loading={isLoading}
          emptyMessage={emptyOr(evaluations, t('risk.noEvaluations'))}
          compact
          stickyHeader
        />
      </div>

      {state && state.disabled_symbols.length > 0 && (
        <div className="card">
          <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 8 }}>
            {t('risk.disabledSymbols')}
          </span>
          <div className="flex gap-2">
            {state.disabled_symbols.map((s) => (
              <StatusBadge key={s} status="suspended" label={s} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
