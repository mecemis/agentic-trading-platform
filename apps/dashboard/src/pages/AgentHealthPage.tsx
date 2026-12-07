// Service health: the gateway's /system/health, which pings every service it
// knows (pinned to the runner by a test). Served at /health.
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import { useSystemHealth } from '@/hooks/useDashboardOverview';
import { healthRows, healthStats } from '@/lib/health';
import type { HealthRow } from '@/lib/health';
import { fmtDuration, fmtTime } from '@/lib/format';

const DASH = '—';
const LATENCY_WARNING_MS = 50;
const LATENCY_DANGER_MS = 100;

type Tr = TFunction<['ops', 'common']>;

function latencyText(ms: number | null): string {
  return ms === null ? DASH : `${Math.round(ms)}ms`;
}

function latencyTone(ms: number | null): string {
  if (ms === null) return 'text-muted';
  if (ms > LATENCY_DANGER_MS) return 'text-red';
  if (ms > LATENCY_WARNING_MS) return 'text-yellow';
  return 'text-green';
}

function buildColumns(t: Tr): ReadonlyArray<Column<HealthRow>> {
  return [
    { key: 'name', header: t('health.colService'), sortable: true },
    {
      key: 'status',
      header: t('health.colStatus'),
      render: (row) => <StatusBadge status={row.status} pulse={row.status !== 'healthy'} />,
    },
    {
      key: 'latencyMs',
      header: t('health.colLatency'),
      align: 'right',
      sortable: true,
      render: (row) => <span className={`font-mono ${latencyTone(row.latencyMs)}`}>{latencyText(row.latencyMs)}</span>,
    },
    { key: 'version', header: t('health.colVersion'), render: (row) => <span className="font-mono">{row.version ?? DASH}</span> },
    {
      key: 'uptimeMs',
      header: t('health.colUptime'),
      align: 'right',
      sortable: true,
      render: (row) => <span className="font-mono">{row.uptimeMs === null ? DASH : fmtDuration(row.uptimeMs)}</span>,
    },
    {
      key: 'error',
      header: t('health.colError'),
      render: (row) =>
        row.error ? <span className="text-red font-mono text-xs">{row.error}</span> : <span className="text-secondary">{DASH}</span>,
    },
  ];
}

export function AgentHealthPage() {
  const { t } = useTranslation(['ops', 'common']);
  const query = useSystemHealth();
  const health = query.data;
  const isLoading = query.isPending;

  const columns = useMemo(() => buildColumns(t), [t]);
  const rows = useMemo(() => (health ? healthRows(health, Date.now()) : []), [health]);
  const stats = healthStats(rows);
  const known = health !== undefined;

  return (
    <div className="page-grid">
      <SectionHeader title={t('health.title')} subtitle={t('health.subtitle')} />

      {query.isError && (
        <p className="text-xs" style={{ color: 'var(--color-red)' }} role="alert">
          {query.error.message}
        </p>
      )}

      <div className="kpi-row">
        <MetricCard label={t('health.totalServices')} value={known ? rows.length : DASH} loading={isLoading} />
        <MetricCard
          label={t('health.healthy')}
          value={known ? stats.healthy : DASH}
          variant={known ? 'success' : 'default'}
          loading={isLoading}
        />
        <MetricCard
          label={t('health.degraded')}
          value={known ? stats.degraded : DASH}
          variant={stats.degraded > 0 ? 'warning' : 'default'}
          loading={isLoading}
        />
        <MetricCard
          label={t('health.down')}
          value={known ? stats.down : DASH}
          variant={stats.down > 0 ? 'danger' : 'default'}
          loading={isLoading}
        />
        <MetricCard
          label={t('health.avgLatency')}
          value={stats.avgLatencyMs === null ? DASH : stats.avgLatencyMs.toFixed(0)}
          suffix={stats.avgLatencyMs === null ? undefined : 'ms'}
          variant={stats.avgLatencyMs !== null && stats.avgLatencyMs > LATENCY_DANGER_MS ? 'warning' : 'default'}
          loading={isLoading}
        />
      </div>

      {rows.length > 0 && (
        <div className="card">
          <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 12 }}>
            {t('health.serviceGrid')}
          </span>
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(180px, 1fr))',
              gap: 'var(--space-3)',
            }}
          >
            {rows.map((svc) => (
              <div key={svc.name} className="card-alt flex flex-col gap-1" style={{ padding: 'var(--space-3)' }}>
                <div className="flex items-center justify-between">
                  <span className="text-sm font-medium text-primary">{svc.name}</span>
                  <StatusBadge status={svc.status} size="sm" pulse={svc.status !== 'healthy'} />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs text-muted">{t('health.latency')}</span>
                  <span className="font-mono text-xs">{latencyText(svc.latencyMs)}</span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs text-muted">{t('health.uptime')}</span>
                  <span className="font-mono text-xs">{svc.uptimeMs === null ? DASH : fmtDuration(svc.uptimeMs)}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px 16px 0' }}>
          <span className="text-sm font-semibold text-secondary">{t('health.serviceDetails')}</span>
          {health && <p className="text-xs text-secondary">{t('health.checkedAt', { time: fmtTime(health.timestamp) })}</p>}
        </div>
        <DataTable
          columns={columns}
          data={rows}
          keyExtractor={(r) => r.name}
          loading={isLoading}
          emptyMessage={query.isError ? t('common:overview.unavailable') : undefined}
          compact
          stickyHeader
        />
      </div>
    </div>
  );
}
