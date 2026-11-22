import { useState, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { StatusBadge, DataTable, ConfirmDialog, SectionHeader } from '@/components/ui';
import type { Column } from '@/components/ui';
import type { AuditEntry } from '@/types';
import { mockAuditEntries, mockRiskState } from '@/mocks/data';
import { ResearchControlCard } from '@/components/ResearchControlCard';
import { fmtDateTime } from '@/lib/format';

function buildAuditColumns(t: TFunction<'ops'>): ReadonlyArray<Column<AuditEntry>> {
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
      render: (row) => <span className="font-mono text-xs">{row.target ?? '\u2014'}</span>,
    },
    {
      key: 'environment',
      header: t('admin.colEnv'),
      render: (row) => <StatusBadge status={row.environment} size="sm" />,
    },
    {
      key: 'traceId',
      header: t('admin.colTrace'),
      render: (row) => (
        <span className="font-mono text-xs text-muted">{row.traceId ?? '\u2014'}</span>
      ),
    },
  ];
}

interface RiskParam {
  readonly key: string;
  readonly label: string;
  readonly value: number;
  readonly unit: string;
}

export function AdminPage() {
  const { t } = useTranslation('ops');
  const [killConfirmOpen, setKillConfirmOpen] = useState(false);
  const [maintenanceConfirmOpen, setMaintenanceConfirmOpen] = useState(false);
  const [tab, setTab] = useState<'controls' | 'audit'>('controls');

  const risk = mockRiskState;
  const auditColumns = useMemo(() => buildAuditColumns(t), [t]);

  const riskParams: readonly RiskParam[] = useMemo(() => [
    { key: 'globalRiskMultiplier', label: t('admin.paramGlobalRiskMultiplier'), value: risk.globalRiskMultiplier, unit: 'x' },
    { key: 'maxGrossExposurePct', label: t('admin.paramMaxGrossExposure'), value: 85, unit: '%' },
    { key: 'maxDailyLoss', label: t('admin.paramMaxDailyLoss'), value: 5000, unit: '$' },
    { key: 'maxDrawdownPct', label: t('admin.paramMaxDrawdown'), value: 10, unit: '%' },
    { key: 'maxPositionCount', label: t('admin.paramMaxOpenPositions'), value: 20, unit: '' },
    { key: 'concentrationLimit', label: t('admin.paramConcentrationLimit'), value: 0.4, unit: '' },
  ], [risk, t]);

  return (
    <div className="page-grid">
      <SectionHeader title={t('admin.title')} subtitle={t('admin.subtitle')} />

      <div className="tabs">
        <button
          className={`tabs__tab ${tab === 'controls' ? 'tabs__tab--active' : ''}`}
          onClick={() => setTab('controls')}
        >
          {t('admin.tabControls')}
        </button>
        <button
          className={`tabs__tab ${tab === 'audit' ? 'tabs__tab--active' : ''}`}
          onClick={() => setTab('audit')}
        >
          {t('admin.tabAudit')}
        </button>
      </div>

      {tab === 'controls' && (
        <>
          {/* System Controls */}
          <div className="card">
            <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 16 }}>
              {t('admin.systemControls')}
            </span>
            <div className="flex gap-3">
              <button
                className="btn btn--danger"
                onClick={() => setKillConfirmOpen(true)}
                style={{
                  padding: '10px 24px',
                  fontSize: 'var(--text-sm)',
                  fontWeight: 'var(--weight-semibold)',
                  color: '#fff',
                  background: 'var(--color-red)',
                  border: '1px solid var(--color-red)',
                  borderRadius: 'var(--radius-md)',
                  cursor: 'pointer',
                }}
              >
                {risk.killSwitchActive ? t('admin.deactivateKillSwitch') : t('admin.activateKillSwitch')}
              </button>
              <button
                className="btn btn--warning"
                onClick={() => setMaintenanceConfirmOpen(true)}
                style={{
                  padding: '10px 24px',
                  fontSize: 'var(--text-sm)',
                  fontWeight: 'var(--weight-semibold)',
                  color: '#000',
                  background: 'var(--color-yellow)',
                  border: '1px solid var(--color-yellow)',
                  borderRadius: 'var(--radius-md)',
                  cursor: 'pointer',
                }}
              >
                {risk.maintenanceMode ? t('admin.exitMaintenance') : t('admin.enterMaintenance')}
              </button>
            </div>

            {/* Status indicators */}
            <div className="flex gap-4" style={{ marginTop: 16 }}>
              <div className="flex items-center gap-2">
                <span className="text-xs text-muted">{t('admin.killSwitchLabel')}</span>
                <StatusBadge status={risk.killSwitchActive ? 'critical' : 'healthy'} />
              </div>
              <div className="flex items-center gap-2">
                <span className="text-xs text-muted">{t('admin.maintenanceLabel')}</span>
                <StatusBadge status={risk.maintenanceMode ? 'degraded' : 'healthy'} />
              </div>
            </div>
          </div>

          {/* Research Intelligence control (real-wired to llm-research-svc) */}
          <ResearchControlCard />

          {/* Risk Parameters */}
          <div className="card">
            <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 16 }}>
              {t('admin.riskParameters')}
            </span>
            <div style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))',
              gap: 'var(--space-3)',
            }}>
              {riskParams.map((param) => (
                <div
                  key={param.key}
                  className="card-alt flex items-center justify-between"
                  style={{ padding: 'var(--space-3)' }}
                >
                  <span className="text-sm text-secondary">{param.label}</span>
                  <span className="font-mono font-semibold text-primary">
                    {param.value}{param.unit}
                  </span>
                </div>
              ))}
            </div>
            <p className="text-xs text-muted" style={{ marginTop: 12 }}>
              {t('admin.riskParamsNote')}
            </p>
          </div>

          {/* Disabled Symbols */}
          <div className="card">
            <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 12 }}>
              {t('admin.disabledSymbols')}
            </span>
            {risk.disabledSymbols.length === 0 ? (
              <span className="text-sm text-muted">{t('admin.noDisabledSymbols')}</span>
            ) : (
              <div className="flex gap-2">
                {risk.disabledSymbols.map((s) => (
                  <StatusBadge key={s} status="suspended" label={s} />
                ))}
              </div>
            )}
          </div>
        </>
      )}

      {tab === 'audit' && (
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <DataTable
            columns={auditColumns}
            data={mockAuditEntries}
            keyExtractor={(r) => r.id}
            compact
            stickyHeader
            maxHeight="500px"
          />
        </div>
      )}

      {/* Confirm dialogs */}
      <ConfirmDialog
        open={killConfirmOpen}
        title={risk.killSwitchActive ? t('admin.deactivateKillSwitch') : t('admin.activateKillSwitch')}
        message={risk.killSwitchActive ? t('admin.confirmKillDeactivateMsg') : t('admin.confirmKillActivateMsg')}
        confirmLabel={risk.killSwitchActive ? t('admin.confirmDeactivate') : t('admin.activateKillSwitch')}
        variant="danger"
        requireTypedConfirmation={risk.killSwitchActive ? undefined : 'KILL'}
        onConfirm={() => setKillConfirmOpen(false)}
        onCancel={() => setKillConfirmOpen(false)}
      />

      <ConfirmDialog
        open={maintenanceConfirmOpen}
        title={risk.maintenanceMode ? t('admin.confirmExitMaintenanceTitle') : t('admin.confirmEnterMaintenanceTitle')}
        message={
          risk.maintenanceMode ? t('admin.confirmExitMaintenanceMsg') : t('admin.confirmEnterMaintenanceMsg')
        }
        confirmLabel={risk.maintenanceMode ? t('admin.exitMaintenance') : t('admin.enterMaintenance')}
        variant="warning"
        onConfirm={() => setMaintenanceConfirmOpen(false)}
        onCancel={() => setMaintenanceConfirmOpen(false)}
      />
    </div>
  );
}
