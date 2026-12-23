// Alerts & Notifications: notification-svc's feed of Prometheus alerts and
// operator events. Served at /incidents so existing links keep working.
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { MetricCard, StatusBadge, DataTable, FilterBar, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import { isDownstreamError } from '@/types/overview';
import { NOTIFICATION_SEVERITIES, NOTIFICATION_SOURCES } from '@/types/notifications';
import type { NotificationItem } from '@/types/notifications';
import { useDashboardNotifications } from '@/hooks/useDashboardOverview';
import { filterNotifications, notificationStats } from '@/lib/notifications';
import type { NotificationFilters } from '@/lib/notifications';
import { fmtDateTime, fmtRelative } from '@/lib/format';
import { describeNotification } from '@/lib/notificationText';

const DASH = '—';
const NO_FILTERS: NotificationFilters = { severity: '', source: '' };

type Tr = TFunction<['ops', 'common']>;

const SEVERITY_LABEL = {
  critical: 'incidents.sevCritical',
  warning: 'incidents.sevWarning',
  info: 'incidents.sevInfo',
} as const;

const SOURCE_LABEL = {
  event: 'incidents.srcEvent',
  alertmanager: 'incidents.srcAlertmanager',
} as const;

function sourceLabel(t: Tr, source: string): string {
  const key = SOURCE_LABEL[source as keyof typeof SOURCE_LABEL];
  return key ? t(key) : source;
}

function buildColumns(t: Tr): ReadonlyArray<Column<NotificationItem>> {
  return [
    {
      key: 'received_at',
      header: t('incidents.colTime'),
      sortable: true,
      render: (row) => <span className="font-mono text-xs">{fmtDateTime(row.received_at)}</span>,
    },
    { key: 'severity', header: t('incidents.colSeverity'), render: (row) => <StatusBadge status={row.severity} /> },
    { key: 'source', header: t('incidents.colSource'), render: (row) => sourceLabel(t, row.source) },
    {
      key: 'title',
      header: t('incidents.colTitle'),
      render: (row) => <span title={row.title}>{describeNotification(t, row).title}</span>,
    },
    { key: 'text', header: t('incidents.colMessage'), render: (row) => describeNotification(t, row).text },
    {
      key: 'status',
      header: t('incidents.colStatus'),
      render: (row) => (row.status ? <StatusBadge status={row.status} /> : <span className="text-secondary">{DASH}</span>),
    },
  ];
}

export function IncidentsPage() {
  const { t } = useTranslation(['ops', 'common']);
  const [filters, setFilters] = useState<NotificationFilters>(NO_FILTERS);
  const query = useDashboardNotifications();
  const data = query.data;
  const isLoading = query.isPending;

  const columns = useMemo(() => buildColumns(t), [t]);

  const feed = data === undefined || isDownstreamError(data.notifications) ? null : data.notifications;
  const items = feed?.items ?? [];
  const stats = notificationStats(items, Date.now());
  const visible = filterNotifications(items, filters);
  const emptyMessage = data !== undefined && feed === null ? t('common:overview.unavailable') : t('incidents.empty');

  return (
    <div className="page-grid">
      <SectionHeader title={t('incidents.title')} subtitle={t('incidents.subtitle')} />

      {query.isError && (
        <p className="text-xs" style={{ color: 'var(--color-red)' }} role="alert">
          {query.error.message}
        </p>
      )}

      <div className="kpi-row">
        <MetricCard
          label={t('incidents.critical24h')}
          value={feed ? stats.critical24h : DASH}
          variant={stats.critical24h > 0 ? 'danger' : 'default'}
          loading={isLoading}
        />
        <MetricCard
          label={t('incidents.warning24h')}
          value={feed ? stats.warning24h : DASH}
          variant={stats.warning24h > 0 ? 'warning' : 'default'}
          loading={isLoading}
        />
        <MetricCard label={t('incidents.total24h')} value={feed ? stats.total24h : DASH} loading={isLoading} />
        <MetricCard
          label={t('incidents.latest')}
          value={stats.latestAt ? fmtRelative(stats.latestAt) : DASH}
          loading={isLoading}
        />
      </div>

      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px' }}>
          <FilterBar
            filters={[
              {
                key: 'severity',
                label: t('incidents.filterSeverity'),
                options: NOTIFICATION_SEVERITIES.map((s) => ({ value: s, label: t(SEVERITY_LABEL[s]) })),
              },
              {
                key: 'source',
                label: t('incidents.filterSource'),
                options: NOTIFICATION_SOURCES.map((s) => ({ value: s, label: t(SOURCE_LABEL[s]) })),
              },
            ]}
            values={filters}
            onChange={(key, value) => setFilters((prev) => ({ ...prev, [key]: value }))}
            onReset={() => setFilters(NO_FILTERS)}
          />
          {feed && <p className="text-xs text-secondary">{t('incidents.feedHint', { n: feed.limit })}</p>}
        </div>
        <DataTable
          columns={columns}
          data={visible}
          keyExtractor={(r) => r.id}
          loading={isLoading}
          emptyMessage={emptyMessage}
          compact
          stickyHeader
        />
      </div>
    </div>
  );
}
