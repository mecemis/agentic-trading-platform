import { useState, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, FilterBar, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import type { Alert, Incident } from '@/types';
import { mockAlerts, mockIncidents } from '@/mocks/data';
import { fmtDateTime, fmtTime } from '@/lib/format';

function buildAlertColumns(t: TFunction<'ops'>): ReadonlyArray<Column<Alert>> {
  return [
    {
      key: 'severity',
      header: t('incidents.colSeverity'),
      sortable: true,
      render: (row) => <StatusBadge status={row.severity} />,
    },
    { key: 'title', header: t('incidents.colTitle'), sortable: true },
    { key: 'source', header: t('incidents.colSource') },
    {
      key: 'status',
      header: t('incidents.colStatus'),
      sortable: true,
      render: (row) => <StatusBadge status={row.status} />,
    },
    {
      key: 'createdAt',
      header: t('incidents.colCreated'),
      sortable: true,
      render: (row) => <span className="font-mono text-xs">{fmtDateTime(row.createdAt)}</span>,
    },
    {
      key: 'acknowledgedBy',
      header: t('incidents.colAckBy'),
      render: (row) => <span className="text-xs text-muted">{row.acknowledgedBy ?? '—'}</span>,
    },
  ];
}

function buildIncidentColumns(t: TFunction<'ops'>): ReadonlyArray<Column<Incident>> {
  return [
    {
      key: 'severity',
      header: t('incidents.colSeverity'),
      render: (row) => <StatusBadge status={row.severity} />,
    },
    { key: 'title', header: t('incidents.colTitle'), sortable: true },
    {
      key: 'status',
      header: t('incidents.colStatus'),
      sortable: true,
      render: (row) => <StatusBadge status={row.status} />,
    },
    {
      key: 'createdAt',
      header: t('incidents.colOpened'),
      render: (row) => <span className="font-mono text-xs">{fmtDateTime(row.createdAt)}</span>,
    },
    {
      key: 'timeline',
      header: t('incidents.colUpdates'),
      align: 'right',
      render: (row) => <span className="font-mono">{row.timeline.length}</span>,
    },
  ];
}

export function IncidentsPage() {
  const { t } = useTranslation('ops');
  const [filters, setFilters] = useState<Record<string, string>>({ severity: '', status: '' });
  const [tab, setTab] = useState<'alerts' | 'incidents'>('alerts');

  const alertColumns = useMemo(() => buildAlertColumns(t), [t]);
  const incidentColumns = useMemo(() => buildIncidentColumns(t), [t]);

  const filteredAlerts = useMemo(() => {
    let result = [...mockAlerts];
    if (filters.severity) result = result.filter((a) => a.severity === filters.severity);
    if (filters.status) result = result.filter((a) => a.status === filters.status);
    return result;
  }, [filters]);

  const activeAlertCount = mockAlerts.filter((a) => a.status === 'active').length;
  const criticalCount = mockAlerts.filter((a) => a.severity === 'critical' && a.status !== 'resolved').length;
  const openIncidentCount = mockIncidents.filter((i) => i.status !== 'resolved').length;

  const [expandedIncident, setExpandedIncident] = useState<string | null>(null);

  return (
    <div className="page-grid">
      <SectionHeader title={t('incidents.title')} subtitle={t('incidents.subtitle')} />

      <div className="kpi-row">
        <MetricCard
          label={t('incidents.activeAlerts')}
          value={activeAlertCount}
          variant={activeAlertCount > 0 ? 'warning' : 'default'}
        />
        <MetricCard
          label={t('incidents.critical')}
          value={criticalCount}
          variant={criticalCount > 0 ? 'danger' : 'default'}
        />
        <MetricCard
          label={t('incidents.openIncidents')}
          value={openIncidentCount}
          variant={openIncidentCount > 0 ? 'warning' : 'default'}
        />
        <MetricCard label={t('incidents.totalAlerts24h')} value={mockAlerts.length} />
      </div>

      <div className="tabs">
        <button
          className={`tabs__tab ${tab === 'alerts' ? 'tabs__tab--active' : ''}`}
          onClick={() => setTab('alerts')}
        >
          {t('incidents.tabAlerts', { n: mockAlerts.length })}
        </button>
        <button
          className={`tabs__tab ${tab === 'incidents' ? 'tabs__tab--active' : ''}`}
          onClick={() => setTab('incidents')}
        >
          {t('incidents.tabIncidents', { n: mockIncidents.length })}
        </button>
      </div>

      {tab === 'alerts' && (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{ padding: '16px' }}>
            <FilterBar
              filters={[
                {
                  key: 'severity',
                  label: t('incidents.filterSeverity'),
                  options: [
                    { value: 'critical', label: t('incidents.sevCritical') },
                    { value: 'high', label: t('incidents.sevHigh') },
                    { value: 'medium', label: t('incidents.sevMedium') },
                    { value: 'low', label: t('incidents.sevLow') },
                  ],
                },
                {
                  key: 'status',
                  label: t('incidents.filterStatus'),
                  options: [
                    { value: 'active', label: t('incidents.statActive') },
                    { value: 'acknowledged', label: t('incidents.statAcknowledged') },
                    { value: 'resolved', label: t('incidents.statResolved') },
                  ],
                },
              ]}
              values={filters}
              onChange={(key, value) => setFilters((prev) => ({ ...prev, [key]: value }))}
              onReset={() => setFilters({ severity: '', status: '' })}
            />
          </div>
          <DataTable
            columns={alertColumns}
            data={filteredAlerts}
            keyExtractor={(r) => r.id}
            compact
            stickyHeader
            maxHeight="400px"
          />
        </div>
      )}

      {tab === 'incidents' && (
        <>
          <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
            <DataTable
              columns={incidentColumns}
              data={mockIncidents}
              keyExtractor={(r) => r.id}
              compact
              onRowClick={(row) => setExpandedIncident(expandedIncident === row.id ? null : row.id)}
            />
          </div>

          {/* Expanded incident timeline */}
          {expandedIncident != null && (() => {
            const inc = mockIncidents.find((i) => i.id === expandedIncident);
            if (inc == null) return null;
            return (
              <div className="card">
                <div className="flex items-center gap-3" style={{ marginBottom: 12 }}>
                  <StatusBadge status={inc.severity} />
                  <span className="text-md font-semibold text-primary">{inc.title}</span>
                  <StatusBadge status={inc.status} />
                </div>
                <p className="text-sm text-secondary" style={{ marginBottom: 16 }}>{inc.description}</p>
                <span className="text-xs font-semibold text-muted uppercase" style={{ display: 'block', marginBottom: 8 }}>
                  {t('incidents.timeline')}
                </span>
                <div className="flex flex-col gap-2">
                  {inc.timeline.map((event, idx) => (
                    <div key={idx} className="flex gap-3 items-start" style={{ paddingLeft: 8, borderLeft: '2px solid var(--border-default)' }}>
                      <span className="font-mono text-xs text-muted" style={{ minWidth: 70 }}>
                        {fmtTime(event.timestamp)}
                      </span>
                      <StatusBadge status={event.action} size="sm" />
                      <span className="text-sm text-secondary">{event.detail}</span>
                      <span className="text-xs text-muted">— {event.actor}</span>
                    </div>
                  ))}
                </div>
              </div>
            );
          })()}
        </>
      )}
    </div>
  );
}
