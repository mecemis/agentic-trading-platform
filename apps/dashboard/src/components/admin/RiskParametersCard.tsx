import { useTranslation } from 'react-i18next';
import { fmtParameter, riskParameterRows } from '@/lib/admin';
import type { RiskLimitsDto } from '@/types/risk';

interface RiskParametersCardProps {
  readonly limits: RiskLimitsDto | null;
  /** Why the limits could not be read. */
  readonly error: string | null;
}

/** The risk envelope as configured in risk-engine, read-only. */
export function RiskParametersCard({ limits, error }: RiskParametersCardProps) {
  const { t } = useTranslation('ops');

  return (
    <div className="card">
      <span className="admin-card__title text-sm font-semibold text-secondary">{t('admin.riskParameters')}</span>

      {error !== null && (
        <p className="admin-error text-sm" role="alert">
          {t('admin.paramsUnavailable', { error })}
        </p>
      )}

      {limits !== null && (
        <>
          <div className="admin-params">
            {riskParameterRows(limits.parameters).map((row) => (
              <div key={row.key} className="admin-params__item card-alt flex items-center justify-between">
                <span className="text-sm text-secondary">{t(`admin.params.${row.key}`)}</span>
                <span className="font-mono font-semibold text-primary">{fmtParameter(row)}</span>
              </div>
            ))}
          </div>
          <p className="admin-note text-xs text-muted">
            {t('admin.riskParamsNote', { multiplier: limits.global_risk_multiplier.toFixed(2) })}
          </p>
        </>
      )}
    </div>
  );
}
