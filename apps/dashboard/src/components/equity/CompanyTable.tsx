import { useTranslation } from 'react-i18next';
import type { EquityCompany } from '@/types/equitySectors';
import { RelativeCell, compactUsd, pct, scoreTone, windowValue } from './cells';

interface Props {
  readonly companies: readonly EquityCompany[];
  readonly limit: number;
}

/**
 * The members of one sector, measured against THAT sector rather than the
 * market. The column header says so, because the same +3pp means "leading its
 * peers" here and "lagging the market" on the board above.
 */
export function CompanyTable({ companies, limit }: Props) {
  const { t } = useTranslation('equity');
  return (
    <table className="data-table eq-companies">
      <thead>
        <tr>
          <th>#</th>
          <th>{t('companies.symbol')}</th>
          <th>{t('companies.industry')}</th>
          <th>{t('companies.marketCap')}</th>
          <th title={t('companies.relativeHint')}>{t('companies.rel1m')}</th>
          <th title={t('companies.relativeHint')}>{t('companies.rel3m')}</th>
          <th title={t('companies.distanceHint')}>{t('companies.distance')}</th>
          <th title={t('companies.volumeHint')}>{t('companies.volume')}</th>
          <th title={t('companies.shortHint')}>{t('companies.short')}</th>
          <th title={t('companies.scoreHint')}>{t('companies.score')}</th>
        </tr>
      </thead>
      <tbody>
        {companies.slice(0, limit).map((company, index) => (
          <tr key={company.symbol}>
            <td className="text-muted">{index + 1}</td>
            <td className="eq-companies__symbol">
              <strong>{company.symbol}</strong>
              {company.name && <div className="text-muted eq-companies__name">{company.name}</div>}
            </td>
            <td className="text-muted eq-companies__industry">{company.industry ?? '—'}</td>
            <td>{compactUsd(company.market_cap)}</td>
            <td>
              <RelativeCell value={windowValue(company.relative_to_sector, '1m')} />
            </td>
            <td>
              <RelativeCell value={windowValue(company.relative_to_sector, '3m')} />
            </td>
            <td className="text-muted">{pct(company.distance_to_52w_high_pct)}</td>
            <td className={company.volume_surge != null && company.volume_surge >= 1.5 ? '' : 'text-muted'}>
              {company.volume_surge == null ? '—' : `${company.volume_surge.toFixed(1)}×`}
            </td>
            <td className="text-muted">
              {company.days_to_cover == null ? '—' : t('companies.daysToCover', { days: company.days_to_cover.toFixed(1) })}
            </td>
            <td>
              <span style={{ color: scoreTone(company.score) }}>{company.score.toFixed(3)}</span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
