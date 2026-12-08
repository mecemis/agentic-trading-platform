import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { SectionHeader, StatusBadge } from '@/components/ui';
import { ResearchControlCard } from '@/components/ResearchControlCard';
import { AuditLogPanel } from '@/components/admin/AuditLogPanel';
import { GuardControlsCard } from '@/components/admin/GuardControlsCard';
import { RiskParametersCard } from '@/components/admin/RiskParametersCard';
import { useDashboardRisk } from '@/hooks/useDashboardOverview';
import { DASHBOARD_ENVIRONMENT as ENVIRONMENT } from '@/lib/admin';
import { slot } from '@/lib/downstream';

type Tab = 'controls' | 'audit';

export function AdminPage() {
  const { t } = useTranslation('ops');
  const [tab, setTab] = useState<Tab>('controls');
  const risk = useDashboardRisk(ENVIRONMENT);

  const state = slot(risk.data?.state, risk.error);
  const limits = slot(risk.data?.limits, risk.error);

  return (
    <div className="page-grid">
      <SectionHeader title={t('admin.title')} subtitle={t('admin.subtitle')} />

      <div className="tabs">
        <button
          type="button"
          className={`tabs__tab ${tab === 'controls' ? 'tabs__tab--active' : ''}`}
          onClick={() => setTab('controls')}
        >
          {t('admin.tabControls')}
        </button>
        <button
          type="button"
          className={`tabs__tab ${tab === 'audit' ? 'tabs__tab--active' : ''}`}
          onClick={() => setTab('audit')}
        >
          {t('admin.tabAudit')}
        </button>
      </div>

      {tab === 'controls' && (
        <>
          <GuardControlsCard environment={ENVIRONMENT} state={state.value} error={state.error} />

          {/* Research Intelligence control (wired to llm-research-svc) */}
          <ResearchControlCard />

          <RiskParametersCard limits={limits.value} error={limits.error} />

          {state.value !== null && (
            <div className="card">
              <span className="admin-card__title text-sm font-semibold text-secondary">
                {t('admin.disabledSymbols')}
              </span>
              {state.value.disabled_symbols.length === 0 ? (
                <span className="text-sm text-muted">{t('admin.noDisabledSymbols')}</span>
              ) : (
                <div className="flex gap-2">
                  {state.value.disabled_symbols.map((s) => (
                    <StatusBadge key={s} status="suspended" label={s} />
                  ))}
                </div>
              )}
              <p className="admin-note text-xs text-muted">{t('admin.disabledSymbolsNote')}</p>
            </div>
          )}
        </>
      )}

      {tab === 'audit' && <AuditLogPanel />}
    </div>
  );
}
