// The two AI reads on the equity sector page.
//
// Both use the shared analysis shell (manual trigger, permanent client cache,
// backend dropdown) so they behave exactly like every other analysis here.
//
// The bodies keep one distinction visible throughout: the tactical (1-3 month)
// and thematic (6-12 month) stances are shown SIDE BY SIDE, never merged. They
// routinely disagree — a sector can be gaining tactically while already crowded
// thematically — and averaging them would erase the most useful thing the read
// has to say.

import { useTranslation } from 'react-i18next';
import { equitySectorsApi } from '@/api/equitySectors';
import { AnalysisModalShell } from '@/components/narrative/analysis/AnalysisModalShell';
import type { AnalysisBackends } from '@/types/narrative';
import type { SectorCompaniesResponse, SectorOutlookResponse } from '@/types/equitySectors';
import { STANCE_TONE } from './cells';

interface ControlProps {
  readonly backends: AnalysisBackends | undefined;
  readonly backend: string | undefined;
  readonly onBackendChange: (backend: string) => void;
  readonly onClose: () => void;
}

function List({ title, items }: { readonly title: string; readonly items: readonly string[] }) {
  if (items.length === 0) return null;
  return (
    <section className="eq-analysis__section">
      <h4>{title}</h4>
      <ul>
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </section>
  );
}

function OutlookBody({ data }: { readonly data: SectorOutlookResponse }) {
  const { t } = useTranslation('equity');
  const a = data.analysis;
  return (
    <div className="eq-analysis">
      <p className="eq-analysis__lead">{a.market_read}</p>

      <div className="eq-analysis__verdicts">
        <div>
          <h4>{t('analysis.gaining')}</h4>
          <p className="eq-analysis__keys text-green">{a.gaining.join(', ') || '—'}</p>
        </div>
        <div>
          <h4>{t('analysis.fading')}</h4>
          <p className="eq-analysis__keys text-red">{a.fading.join(', ') || '—'}</p>
        </div>
      </div>

      <h4>{t('analysis.callsTitle')}</h4>
      <p className="text-muted eq-analysis__hint">{t('analysis.horizonHint')}</p>
      <ul className="eq-analysis__calls">
        {a.calls.map((call) => (
          <li key={call.key}>
            <div className="eq-analysis__call-head">
              <strong>{call.label}</strong>
              <span className="eq-stance" style={{ color: STANCE_TONE[call.tactical_stance] }}>
                {t('analysis.tactical')}: {t(`analysis.stance.${call.tactical_stance}`)}
              </span>
              <span className="eq-stance" style={{ color: STANCE_TONE[call.thematic_stance] }}>
                {t('analysis.thematic')}: {t(`analysis.stance.${call.thematic_stance}`)}
              </span>
              <span className="text-muted">{t(`analysis.conviction.${call.conviction}`)}</span>
            </div>
            <p>{call.rationale}</p>
            {call.drivers.length > 0 && (
              <p className="text-muted eq-analysis__sub">
                {t('analysis.drivers')}: {call.drivers.join(' · ')}
              </p>
            )}
            {call.risks.length > 0 && (
              <p className="text-muted eq-analysis__sub">
                {t('analysis.risks')}: {call.risks.join(' · ')}
              </p>
            )}
          </li>
        ))}
      </ul>

      {/* Boxed and separate: this is where the model argues AGAINST the measured
          board, which is the one part of the read the table cannot show. */}
      {a.contrarian_note && (
        <section className="eq-analysis__section eq-analysis__contrarian">
          <h4>{t('analysis.contrarian')}</h4>
          <p>{a.contrarian_note}</p>
        </section>
      )}
      {a.news_read && (
        <section className="eq-analysis__section">
          <h4>{t('analysis.newsRead')}</h4>
          <p>{a.news_read}</p>
        </section>
      )}
      <List title={t('analysis.caveats')} items={a.caveats} />
    </div>
  );
}

function CompaniesBody({ data }: { readonly data: SectorCompaniesResponse }) {
  const { t } = useTranslation('equity');
  const a = data.analysis;
  return (
    <div className="eq-analysis">
      <p className="eq-analysis__lead">{a.sector_read}</p>
      <ol className="eq-analysis__companies">
        {a.companies.map((company) => (
          <li key={company.symbol}>
            <div className="eq-analysis__call-head">
              <strong>{company.symbol}</strong>
              <span className="text-muted">{t(`analysis.conviction.${company.conviction}`)}</span>
            </div>
            <p>{company.potential}</p>
            {company.evidence.length > 0 && (
              <p className="text-muted eq-analysis__sub">
                {t('analysis.evidence')}: {company.evidence.join(' · ')}
              </p>
            )}
            {/* Every ranked name carries its falsifier — a ranking without one
                is a tip sheet, which is the thing this page must not become. */}
            {company.what_would_break_it.length > 0 && (
              <p className="text-muted eq-analysis__sub">
                {t('analysis.breaks')}: {company.what_would_break_it.join(' · ')}
              </p>
            )}
          </li>
        ))}
      </ol>
      <List title={t('analysis.avoid')} items={a.avoid} />
      <List title={t('analysis.caveats')} items={a.caveats} />
    </div>
  );
}

export function SectorOutlookModal({ backends, backend, onBackendChange, onClose }: ControlProps) {
  const { t } = useTranslation('equity');
  return (
    <AnalysisModalShell<SectorOutlookResponse>
      title={t('analysis.outlookTitle')}
      queryKey={['equity-sector-outlook']}
      queryFn={() => equitySectorsApi.analyzeOutlook(backend)}
      backends={backends}
      backend={backend}
      onBackendChange={onBackendChange}
      onClose={onClose}
      renderBody={(data) => <OutlookBody data={data} />}
    />
  );
}

export function SectorCompaniesModal({
  sectorKey,
  sectorLabel,
  backends,
  backend,
  onBackendChange,
  onClose,
}: ControlProps & { readonly sectorKey: string; readonly sectorLabel: string }) {
  const { t } = useTranslation('equity');
  return (
    <AnalysisModalShell<SectorCompaniesResponse>
      title={t('analysis.companiesTitle', { sector: sectorLabel })}
      queryKey={['equity-sector-companies', sectorKey]}
      queryFn={() => equitySectorsApi.analyzeSector(sectorKey, backend)}
      backends={backends}
      backend={backend}
      onBackendChange={onBackendChange}
      onClose={onClose}
      renderBody={(data) => <CompaniesBody data={data} />}
    />
  );
}
