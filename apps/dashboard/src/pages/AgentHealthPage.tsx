import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import type { ServiceHealth } from '@/types';
import { mockServiceHealth } from '@/mocks/data';
import { fmtTime } from '@/lib/format';

function buildServiceColumns(t: TFunction<'ops'>): ReadonlyArray<Column<ServiceHealth>> {
  return [
    { key: 'name', header: t('health.colService'), sortable: true },
    {
      key: 'status',
      header: t('health.colStatus'),
      render: (row) => <StatusBadge status={row.status} pulse={row.status !== 'healthy'} />,
    },
    { key: 'port', header: t('health.colPort'), align: 'right' },
    {
      key: 'latencyMs',
      header: t('health.colLatency'),
      align: 'right',
      sortable: true,
      render: (row) => {
        const lat = row.latencyMs;
        const color = lat == null ? 'text-muted' : lat > 100 ? 'text-red' : lat > 50 ? 'text-yellow' : 'text-green';
        return <span className={`font-mono ${color}`}>{lat ?? '—'}ms</span>;
      },
    },
    { key: 'version', header: t('health.colVersion') },
    { key: 'uptime', header: t('health.colUptime') },
    {
      key: 'lastCheckedAt',
      header: t('health.colLastCheck'),
      render: (row) => <span className="font-mono text-xs text-muted">{fmtTime(row.lastCheckedAt)}</span>,
    },
  ];
}

export function AgentHealthPage() {
  const { t } = useTranslation('ops');
  const serviceColumns = useMemo(() => buildServiceColumns(t), [t]);
  const healthyCount = mockServiceHealth.filter((s) => s.status === 'healthy').length;
  const degradedCount = mockServiceHealth.filter((s) => s.status === 'degraded').length;
  const downCount = mockServiceHealth.filter((s) => s.status === 'down').length;
  const avgLatency = mockServiceHealth.reduce((sum, s) => sum + (s.latencyMs ?? 0), 0) / mockServiceHealth.length;

  return (
    <div className="page-grid">
      <SectionHeader title={t('health.title')} subtitle={t('health.subtitle')} />

      <div className="kpi-row">
        <MetricCard label={t('health.totalServices')} value={mockServiceHealth.length} />
        <MetricCard label={t('health.healthy')} value={healthyCount} variant="success" />
        <MetricCard
          label={t('health.degraded')}
          value={degradedCount}
          variant={degradedCount > 0 ? 'warning' : 'default'}
        />
        <MetricCard label={t('health.down')} value={downCount} variant={downCount > 0 ? 'danger' : 'default'} />
        <MetricCard
          label={t('health.avgLatency')}
          value={avgLatency.toFixed(0)}
          suffix="ms"
          variant={avgLatency > 100 ? 'warning' : 'default'}
        />
      </div>

      {/* Status overview grid */}
      <div className="card">
        <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 12 }}>
          {t('health.serviceGrid')}
        </span>
        <div style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fill, minmax(180px, 1fr))',
          gap: 'var(--space-3)',
        }}>
          {mockServiceHealth.map((svc) => (
            <div
              key={svc.name}
              className="card-alt flex flex-col gap-1"
              style={{ padding: 'var(--space-3)' }}
            >
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium text-primary">{svc.name}</span>
                <StatusBadge status={svc.status} size="sm" pulse={svc.status !== 'healthy'} />
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs text-muted">{t('health.latency')}</span>
                <span className="font-mono text-xs">{svc.latencyMs ?? '—'}ms</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs text-muted">{t('health.uptime')}</span>
                <span className="font-mono text-xs">{svc.uptime}</span>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Detailed table */}
      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px 16px 0' }}>
          <span className="text-sm font-semibold text-secondary">{t('health.serviceDetails')}</span>
        </div>
        <DataTable
          columns={serviceColumns}
          data={mockServiceHealth}
          keyExtractor={(r) => r.name}
          compact
          stickyHeader
        />
      </div>
    </div>
  );
}
