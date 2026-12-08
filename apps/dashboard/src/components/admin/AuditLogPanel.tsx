import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { DataTable, StatusBadge } from '@/components/ui';
import type { Column } from '@/components/ui';
import { useDashboardAudit } from '@/hooks/useDashboardOverview';
import { auditRows, type AuditRow } from '@/lib/admin';
import { fmtDateTime } from '@/lib/format';
import { isDownstreamError } from '@/types/overview';

const DASH = '—';

function buildColumns(t: TFunction<'ops'>): ReadonlyArray<Column<AuditRow>> {
  return [
    {
      key: 'createdAt',
      header: t('admin.colTime'),
      sortable: true,
      render: (row) => <span className="font-mono text-xs">{fmtDateTime(row.createdAt)}</span>,
    },
    { key: 'eventType', header: t('admin.colEvent'), sortable: true },
    { key: 'source', header: t('admin.colSource') },
    {
      key: 'actor',
      header: t('admin.colActor'),
      render: (row) => <span className="text-xs">{row.actor ?? t('admin.actorSystem')}</span>,
    },
    { key: 'action', header: t('admin.colAction') },
    {
      key: 'target',
      header: t('admin.colTarget'),
      render: (row) => <span className="font-mono text-xs">{row.target ?? DASH}</span>,
    },
    {
      key: 'environment',
      header: t('admin.colEnv'),
      render: (row) => <StatusBadge status={row.environment} size="sm" />,
    },
    {
      key: 'traceId',
      header: t('admin.colTrace'),
      render: (row) => <span className="font-mono text-xs text-muted">{row.traceId ?? DASH}</span>,
    },
  ];
}

/** The newest audit-svc events, newest first. */
export function AuditLogPanel() {
  const { t } = useTranslation('ops');
  const audit = useDashboardAudit();
  const columns = useMemo(() => buildColumns(t), [t]);

  const events = audit.data?.events;
  const error = audit.isError
    ? audit.error.message
    : events !== undefined && isDownstreamError(events)
      ? events.error
      : null;
  const page = events !== undefined && !isDownstreamError(events) ? events : null;
  const rows = useMemo(() => (page === null ? [] : auditRows(page.items)), [page]);

  return (
    <div className="card admin-audit">
      {error !== null && (
        <p className="admin-audit__message admin-error text-sm" role="alert">
          {t('admin.auditUnavailable', { error })}
        </p>
      )}
      {page !== null && page.total > 0 && (
        <p className="admin-audit__message text-xs text-muted">
          {t('admin.auditHint', { count: rows.length, total: page.total })}
        </p>
      )}
      {error === null && (
        <DataTable
          columns={columns}
          data={rows}
          keyExtractor={(r) => r.key}
          loading={audit.isLoading}
          emptyMessage={t('admin.emptyAudit')}
          compact
          stickyHeader
          maxHeight="500px"
        />
      )}
    </div>
  );
}
