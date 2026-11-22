import { useTranslation } from 'react-i18next';
import { StatusBadge } from '@/components/ui';
import { usePlatformStatus } from '@/hooks/useSettings';

/** Read-only aggregated service health (GET /api/v1/admin/status). */
export function PlatformStatusCard() {
  const { t } = useTranslation(['settings', 'common']);
  const statusQuery = usePlatformStatus();
  const data = statusQuery.data;

  return (
    <div className="card settings-card" data-testid="platform-status-card">
      <div className="settings-card__header">
        <span className="text-sm font-semibold text-secondary">{t('platform.title')}</span>
        {data !== undefined && (
          <StatusBadge status={data.status === 'healthy' ? 'healthy' : 'degraded'} label={data.status} />
        )}
      </div>

      {statusQuery.isLoading && <span className="text-sm text-muted">{t('common:states.loading')}</span>}
      {statusQuery.isError && (
        <span className="text-sm" style={{ color: 'var(--color-red)' }}>
          {t('platform.unavailable')}
        </span>
      )}

      {data !== undefined && (
        <ul className="settings-card__services">
          {Object.entries(data.details.services).map(([name, svc]) => (
            <li key={name} className="settings-card__service">
              <span className="font-mono text-xs">{name}</span>
              <StatusBadge
                status={svc.status === 'healthy' || svc.status === 'ok' ? 'healthy' : 'critical'}
                label={svc.status}
              />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
