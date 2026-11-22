import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import type { RiskEvaluation } from '@/types';
import { mockRiskState, mockRecentRiskEvaluations, mockPortfolioSnapshot } from '@/mocks/data';
import { fmtTime } from '@/lib/format';

function buildEvalColumns(t: TFunction<'ops'>): ReadonlyArray<Column<RiskEvaluation>> {
  return [
    {
      key: 'evaluatedAt',
      header: t('risk.colTime'),
      sortable: true,
      render: (row) => <span className="font-mono text-xs">{fmtTime(row.evaluatedAt)}</span>,
    },
    { key: 'symbol', header: t('risk.colSymbol'), sortable: true },
    { key: 'direction', header: t('risk.colDirection') },
    {
      key: 'verdict',
      header: t('risk.colVerdict'),
      render: (row) => <StatusBadge status={row.verdict} />,
    },
    {
      key: 'checksPassed',
      header: t('risk.colPassed'),
      align: 'right',
      render: (row) => <span className="text-green font-mono">{row.checksPassed.length}</span>,
    },
    {
      key: 'checksFailed',
      header: t('risk.colFailed'),
      align: 'right',
      render: (row) => (
        <span className={`font-mono ${row.checksFailed.length > 0 ? 'text-red font-semibold' : 'text-secondary'}`}>
          {row.checksFailed.length}
        </span>
      ),
    },
    {
      key: 'traceId',
      header: t('risk.colTrace'),
      render: (row) => <span className="font-mono text-xs text-muted">{row.traceId}</span>,
    },
  ];
}

interface UtilizationRow {
  readonly metric: string;
  readonly current: number;
  readonly limit: number;
  readonly utilization: number;
}

function buildUtilizationColumns(t: TFunction<'ops'>): ReadonlyArray<Column<UtilizationRow>> {
  return [
    { key: 'metric', header: t('risk.colMetric') },
    {
      key: 'current',
      header: t('risk.colCurrent'),
      align: 'right',
      render: (row) => <span className="font-mono">{row.current.toLocaleString('en-US')}</span>,
    },
    {
      key: 'limit',
      header: t('risk.colLimit'),
      align: 'right',
      render: (row) => <span className="font-mono text-muted">{row.limit.toLocaleString('en-US')}</span>,
    },
    {
      key: 'utilization',
      header: t('risk.colUtilization'),
      align: 'right',
      render: (row) => {
        const pct = row.utilization * 100;
        const color = pct > 90 ? 'text-red' : pct > 70 ? 'text-yellow' : 'text-green';
        return (
          <div className="flex items-center justify-end gap-2">
            <div style={{ width: 60, height: 6, background: 'var(--bg-elevated)', borderRadius: 3, overflow: 'hidden' }}>
              <div style={{
                width: `${Math.min(pct, 100)}%`,
                height: '100%',
                background: pct > 90 ? 'var(--color-red)' : pct > 70 ? 'var(--color-yellow)' : 'var(--color-green)',
                borderRadius: 3,
              }} />
            </div>
            <span className={`font-mono ${color}`}>{pct.toFixed(0)}%</span>
          </div>
        );
      },
    },
  ];
}

export function RiskPage() {
  const { t } = useTranslation('ops');
  const risk = mockRiskState;
  const snap = mockPortfolioSnapshot;

  const evalColumns = useMemo(() => buildEvalColumns(t), [t]);
  const utilizationColumns = useMemo(() => buildUtilizationColumns(t), [t]);

  const approvalRate = useMemo(() => {
    const total = mockRecentRiskEvaluations.length;
    const approved = mockRecentRiskEvaluations.filter((e) => e.verdict === 'approved').length;
    return total > 0 ? (approved / total) * 100 : 0;
  }, []);

  const rejectionCount = useMemo(
    () => mockRecentRiskEvaluations.filter((e) => e.verdict === 'rejected').length,
    [],
  );

  const utilizationRows: readonly UtilizationRow[] = useMemo(() => [
    {
      metric: t('risk.metricGrossExposure'),
      current: risk.grossExposure,
      limit: snap.totalEquity * 0.85,
      utilization: risk.grossExposure / (snap.totalEquity * 0.85),
    },
    {
      metric: t('risk.metricDailyLoss'),
      current: Math.abs(Math.min(risk.dailyPnl, 0)),
      limit: 5000,
      utilization: Math.abs(Math.min(risk.dailyPnl, 0)) / 5000,
    },
    {
      metric: t('risk.metricDrawdown'),
      current: risk.currentDrawdownPct,
      limit: 10,
      utilization: risk.currentDrawdownPct / 10,
    },
    {
      metric: t('risk.metricOpenPositions'),
      current: risk.openPositionCount,
      limit: 20,
      utilization: risk.openPositionCount / 20,
    },
    {
      metric: t('risk.metricConcentration'),
      current: snap.concentrationHhi,
      limit: 0.4,
      utilization: snap.concentrationHhi / 0.4,
    },
  ], [risk, snap, t]);

  return (
    <div className="page-grid">
      <SectionHeader title={t('risk.title')} subtitle={t('risk.subtitle')} />

      <div className="kpi-row">
        <MetricCard
          label={t('risk.killSwitch')}
          value={risk.killSwitchActive ? t('risk.killActive') : t('risk.killOff')}
          variant={risk.killSwitchActive ? 'danger' : 'success'}
        />
        <MetricCard
          label={t('risk.riskMultiplier')}
          value={`${risk.globalRiskMultiplier}x`}
          variant={risk.globalRiskMultiplier < 1 ? 'warning' : 'default'}
        />
        <MetricCard
          label={t('risk.approvalRate')}
          value={approvalRate.toFixed(0)}
          suffix="%"
          variant={approvalRate < 50 ? 'danger' : approvalRate < 80 ? 'warning' : 'success'}
        />
        <MetricCard
          label={t('risk.recentRejections')}
          value={rejectionCount}
          variant={rejectionCount > 3 ? 'danger' : rejectionCount > 0 ? 'warning' : 'default'}
        />
        <MetricCard
          label={t('risk.dailyPnl')}
          value={risk.dailyPnl.toFixed(2)}
          prefix="$"
          variant={risk.dailyPnl >= 0 ? 'success' : 'danger'}
        />
        <MetricCard
          label={t('risk.drawdown')}
          value={risk.currentDrawdownPct.toFixed(2)}
          suffix="%"
          variant={risk.currentDrawdownPct > 5 ? 'danger' : 'default'}
        />
      </div>

      {/* Maintenance / Kill switch banner */}
      {risk.killSwitchActive && (
        <div className="card" style={{ borderColor: 'var(--color-red)', background: 'var(--color-red-muted)' }}>
          <span className="text-red font-semibold">
            {t('risk.killBanner', { reason: risk.killSwitchReason ?? t('risk.killNoReason') })}
          </span>
        </div>
      )}
      {risk.maintenanceMode && (
        <div className="card" style={{ borderColor: 'var(--color-yellow)', background: 'var(--color-yellow-muted)' }}>
          <span className="text-yellow font-semibold">{t('risk.maintenanceBanner')}</span>
        </div>
      )}

      {/* Utilization gauges */}
      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px 16px 0' }}>
          <span className="text-sm font-semibold text-secondary">{t('risk.utilizationTitle')}</span>
        </div>
        <DataTable
          columns={utilizationColumns}
          data={utilizationRows}
          keyExtractor={(r) => r.metric}
          compact
        />
      </div>

      {/* Recent evaluations */}
      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px 16px 0' }}>
          <span className="text-sm font-semibold text-secondary">{t('risk.evaluationsTitle')}</span>
        </div>
        <DataTable
          columns={evalColumns}
          data={mockRecentRiskEvaluations}
          keyExtractor={(r) => r.traceId}
          compact
          stickyHeader
        />
      </div>

      {/* Disabled Symbols */}
      {risk.disabledSymbols.length > 0 && (
        <div className="card">
          <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 8 }}>
            {t('risk.disabledSymbols')}
          </span>
          <div className="flex gap-2">
            {risk.disabledSymbols.map((s) => (
              <StatusBadge key={s} status="suspended" label={s} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
