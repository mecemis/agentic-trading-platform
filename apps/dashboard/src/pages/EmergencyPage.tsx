import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { SectionHeader } from '@/components/ui';
import { GuardControlsCard } from '@/components/admin/GuardControlsCard';
import { useDashboardRisk } from '@/hooks/useDashboardOverview';
import { DASHBOARD_ENVIRONMENT } from '@/lib/admin';
import { slot } from '@/lib/downstream';

/**
 * The sidebar's emergency stop: the same audited kill switch and maintenance
 * controls as the Admin page, one click from anywhere.
 */
export function EmergencyPage() {
  const { t } = useTranslation('ops');
  const risk = useDashboardRisk(DASHBOARD_ENVIRONMENT);
  const state = slot(risk.data?.state, risk.error);

  return (
    <div className="emergency-page page-grid">
      <Link to="/overview" className="emergency-page__back text-xs">
        {t('emergency.back')}
      </Link>
      <SectionHeader title={t('emergency.title')} subtitle={t('emergency.subtitle')} />
      <GuardControlsCard environment={DASHBOARD_ENVIRONMENT} state={state.value} error={state.error} />
      <p className="text-xs text-muted">{t('emergency.positionsNote')}</p>
    </div>
  );
}
