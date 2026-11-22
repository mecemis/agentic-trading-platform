// The two AI reads on the Fonlar pages.
//
// Both use the shared analysis shell (manual trigger, permanent client cache,
// backend dropdown) so they behave exactly like every other analysis here.
//
// Two things are kept visible that the sibling analyses do not have to show.
//
// **The evidence basis is rendered, not hidden.** Fund return persistence was
// measured over five years and there is none, so the schema has no option for
// "it has performed well" and every judgement must name what it actually rests
// on. Printing that list is what lets the operator check the model obeyed.
//
// **Tactical and thematic stances sit side by side, never merged.** They
// routinely disagree, and averaging them would erase the most useful thing the
// read has to say.

import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { fundsApi } from '@/api/funds';
import { AnalysisModalShell } from '@/components/narrative/analysis/AnalysisModalShell';
import type { AnalysisBackends } from '@/types/narrative';
import type {
  CategoryRotationResponse,
  HorizonView,
  FundOutlookResponse,
  FundStanding,
  FundWindow,
} from '@/types/funds';

interface ControlProps {
  readonly backends: AnalysisBackends | undefined;
  readonly backend: string | undefined;
  readonly onBackendChange: (backend: string) => void;
  readonly model?: string;
  readonly onModelChange?: (model: string | undefined) => void;
  readonly onClose: () => void;
}

/** Colour follows the comparison, not a recommendation: green means it beat
 *  what the money could otherwise have done. */
const STANDING_TONE: Record<FundStanding, string> = {
  beats_cash: 'var(--color-green)',
  matches_cash: 'var(--text-secondary)',
  trails_cash: 'var(--color-red)',
  mixed: 'var(--color-yellow)',
  insufficient: 'var(--text-muted)',
};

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

function EvidenceBasis({ items }: { readonly items: readonly string[] }) {
  const { t } = useTranslation('funds');
  if (items.length === 0) return null;
  return (
    <p className="text-muted eq-analysis__sub">
      {t('ai.evidenceBasis')}:{' '}
      {items.map((basis) => t(`ai.basis.${basis}` as 'ai.basis.real_return')).join(' · ')}
    </p>
  );
}

function Horizon({ label, view }: { readonly label: string; readonly view: HorizonView }) {
  const { t } = useTranslation('funds');
  return (
    <li>
      <div className="eq-analysis__call-head">
        <strong>{label}</strong>
        <span className="eq-stance" style={{ color: STANDING_TONE[view.stance] }}>
          {t(`ai.standing.${view.stance}` as 'ai.standing.beats_cash')}
        </span>
        <span className="text-muted">
          {t(`ai.conviction.${view.conviction}` as 'ai.conviction.strong')}
        </span>
      </div>
      <p>{view.reasoning}</p>
      {view.drivers.length > 0 && (
        <p className="text-muted eq-analysis__sub">
          {t('ai.drivers')}: {view.drivers.join(' · ')}
        </p>
      )}
    </li>
  );
}

function OutlookBody({ data }: { readonly data: FundOutlookResponse }) {
  const { t } = useTranslation('funds');
  const a = data.analysis;
  return (
    <div className="eq-analysis">
      <div className="eq-analysis__call-head">
        <strong>{a.fon_kodu}</strong>
        <span className="eq-stance" style={{ color: STANDING_TONE[a.standing] }}>
          {t(`ai.standing.${a.standing}` as 'ai.standing.beats_cash')}
        </span>
        <span className="text-muted">{t(`ai.conviction.${a.conviction}` as 'ai.conviction.strong')}</span>
      </div>
      <EvidenceBasis items={a.evidence_basis} />

      {/* The exposure is stated before any horizon, because every one of them
          reasons about THAT rather than about the fund's record. */}
      <p className="text-muted eq-analysis__sub">
        {t('ai.exposure')}: {t(`ai.exposureLabel.${a.exposure}` as 'ai.exposureLabel.gold')}
      </p>

      <h4>{t('ai.horizonsTitle')}</h4>
      <p className="text-muted eq-analysis__hint">{t('ai.horizonsHint')}</p>
      <ul className="eq-analysis__calls">
        <Horizon label={t('ai.horizon.short')} view={a.kisa_vade} />
        <Horizon label={t('ai.horizon.medium')} view={a.orta_vade} />
        <Horizon label={t('ai.horizon.long')} view={a.uzun_vade} />
      </ul>
      {/* Said in the read itself, not only on the scoreboard page: the operator
          should know at the moment of reading that this claim is on the record
          and will be graded, rather than discovering it elsewhere. */}
      {data.forecast_log && (
        <p className="text-muted eq-analysis__sub">
          {data.forecast_log.logged > 0
            ? t('forecast.loggedFromRead', { logged: data.forecast_log.logged })
            : t('forecast.loggedNothing')}{' '}
          <Link to="/funds/forecast">{t('forecast.seeScoreboard')}</Link>
        </p>
      )}

      <h4>{t('ai.whatHappened')}</h4>
      <p className="eq-analysis__lead">{a.what_happened}</p>

      {a.cost_of_holding && (
        <section className="eq-analysis__section">
          <h4>{t('ai.costOfHolding')}</h4>
          <p>{a.cost_of_holding}</p>
        </section>
      )}
      {a.flow_read && (
        <section className="eq-analysis__section">
          <h4>{t('ai.flowRead')}</h4>
          <p>{a.flow_read}</p>
        </section>
      )}
      {/* Boxed and separate: this is where the model argues against the measured
          picture, which is the one part of the read the tables cannot show. */}
      {a.where_the_numbers_mislead && (
        <section className="eq-analysis__section eq-analysis__contrarian">
          <h4>{t('ai.mislead')}</h4>
          <p>{a.where_the_numbers_mislead}</p>
        </section>
      )}
      <List title={t('ai.risks')} items={a.risks} />
      <List title={t('ai.whatWouldChange')} items={a.what_would_change_it} />
      <List title={t('ai.caveats')} items={a.caveats} />
    </div>
  );
}

function RotationBody({ data }: { readonly data: CategoryRotationResponse }) {
  const { t } = useTranslation('funds');
  const a = data.analysis;
  return (
    <div className="eq-analysis">
      <p className="eq-analysis__lead">{a.market_read}</p>

      <div className="eq-analysis__verdicts">
        <div>
          <h4>{t('ai.gaining')}</h4>
          <p className="eq-analysis__keys text-green">{a.gaining.join(', ') || '—'}</p>
        </div>
        <div>
          <h4>{t('ai.losing')}</h4>
          <p className="eq-analysis__keys text-red">{a.losing.join(', ') || '—'}</p>
        </div>
      </div>

      {/* The comparison that decides everything in this market gets its own
          block rather than being buried in the prose. */}
      {a.versus_cash && (
        <section className="eq-analysis__section eq-analysis__contrarian">
          <h4>{t('ai.versusCash')}</h4>
          <p>{a.versus_cash}</p>
        </section>
      )}

      <h4>{t('ai.callsTitle')}</h4>
      <p className="text-muted eq-analysis__hint">{t('ai.horizonHint')}</p>
      <ul className="eq-analysis__calls">
        {a.calls.map((call) => (
          <li key={call.kategori}>
            <div className="eq-analysis__call-head">
              <strong>{call.kategori}</strong>
              <span className="eq-stance" style={{ color: STANDING_TONE[call.tactical_stance] }}>
                {t('ai.tactical')}: {t(`ai.standing.${call.tactical_stance}` as 'ai.standing.beats_cash')}
              </span>
              <span className="eq-stance" style={{ color: STANDING_TONE[call.thematic_stance] }}>
                {t('ai.thematic')}: {t(`ai.standing.${call.thematic_stance}` as 'ai.standing.beats_cash')}
              </span>
              <span className="text-muted">
                {t(`ai.conviction.${call.conviction}` as 'ai.conviction.strong')}
              </span>
            </div>
            <p>{call.rationale}</p>
            <EvidenceBasis items={call.evidence_basis} />
            {call.risks.length > 0 && (
              <p className="text-muted eq-analysis__sub">
                {t('ai.risks')}: {call.risks.join(' · ')}
              </p>
            )}
          </li>
        ))}
      </ul>

      {a.news_read && (
        <section className="eq-analysis__section">
          <h4>{t('ai.newsRead')}</h4>
          <p>{a.news_read}</p>
        </section>
      )}
      <List title={t('ai.caveats')} items={a.caveats} />
    </div>
  );
}

export function FundOutlookModal({
  fonKodu,
  window,
  backends,
  backend,
  onBackendChange,
  model,
  onModelChange,
  onClose,
}: ControlProps & { readonly fonKodu: string; readonly window: FundWindow }) {
  const { t } = useTranslation('funds');
  return (
    <AnalysisModalShell<FundOutlookResponse>
      title={t('ai.outlookTitle', { code: fonKodu })}
      // The window is part of the key: a read of the one-year picture is not a
      // read of the five-year one, and serving a cached one for the other would
      // put the wrong evidence behind the same words.
      queryKey={['fund-outlook', fonKodu, window]}
      queryFn={() => fundsApi.analyzeFund(fonKodu, window, backend, model)}
      backends={backends}
      backend={backend}
      onBackendChange={onBackendChange}
      model={model}
      onModelChange={onModelChange}
      onClose={onClose}
      renderBody={(data) => <OutlookBody data={data} />}
    />
  );
}

export function FundRotationModal({ backends, backend, onBackendChange, onClose }: ControlProps) {
  const { t } = useTranslation('funds');
  return (
    <AnalysisModalShell<CategoryRotationResponse>
      title={t('ai.rotationTitle')}
      queryKey={['fund-rotation']}
      queryFn={() => fundsApi.analyzeRotation(backend)}
      backends={backends}
      backend={backend}
      onBackendChange={onBackendChange}
      onClose={onClose}
      renderBody={(data) => <RotationBody data={data} />}
    />
  );
}
