import { useTranslation } from 'react-i18next';
import type {
  FlowAnalysisResponse,
  MarketAnalysisResponse,
  NarrativeAnalysisResponse,
  PortfolioAnalysisResponse,
  PortfoliosAnalysisResponse,
  RadarAnalysisResponse,
  TokenAnalysisResponse,
} from '@/types/narrative';
import {
  Bullets,
  Chips,
  Confidence,
  PortfolioVerdictBadge,
  PostureBadge,
  StageBadge,
  VerdictBadge,
} from './primitives';

// --- Opportunities ---------------------------------------------------------

export function TokenBody({ data }: { readonly data: TokenAnalysisResponse }) {
  const { t } = useTranslation('narrative');
  const a = data.analysis;
  return (
    <>
      <div className="nrv-an__verdict">
        <VerdictBadge verdict={a.verdict} />
        <Confidence value={a.confidence} />
      </div>
      <p className="nrv-an__summary">{a.summary}</p>
      <p className="nrv-an__metrics">{a.metrics_read}</p>
      <div className="nrv-an__cols">
        <Bullets title={t('body.bullCase')} items={a.bull_case} tone="up" />
        <Bullets title={t('body.bearCase')} items={a.bear_case} tone="down" />
      </div>
      <Chips label={t('body.riskFlags')} items={a.risk_flags} />
    </>
  );
}

export function MarketBody({ data }: { readonly data: MarketAnalysisResponse }) {
  const { t } = useTranslation('narrative');
  const a = data.analysis;
  return (
    <>
      <p className="nrv-an__summary">{a.market_read}</p>
      {a.top_pick.trim() !== '' && (
        <div className="nrv-an__toppick">
          <span className="nrv-an__toppick-label">{t('body.topPick')}</span>
          <span className="nrv-sym">{a.top_pick}</span>
        </div>
      )}
      <ol className="nrv-an__rank">
        {a.ranking.map((r, i) => (
          <li key={`${r.symbol}-${i}`} className="nrv-an__rankrow">
            <span className="nrv-an__rankn">{i + 1}</span>
            <span className="nrv-sym nrv-an__ranksym">{r.symbol}</span>
            <VerdictBadge verdict={r.verdict} />
            <span className="nrv-an__rankwhy">{r.rationale}</span>
          </li>
        ))}
      </ol>
      <Chips label={t('body.avoidNow')} items={a.avoid} />
      <Chips label={t('body.caveats')} items={a.caveats} />
    </>
  );
}

// --- Capital Flows ---------------------------------------------------------

export function FlowBody({ data }: { readonly data: FlowAnalysisResponse }) {
  const { t } = useTranslation('narrative');
  const a = data.analysis;
  return (
    <>
      <div className="nrv-an__verdict">
        <PostureBadge posture={a.posture} />
      </div>
      <p className="nrv-an__summary">{a.regime_read}</p>
      <div className="nrv-an__cols">
        <Bullets title={t('body.rotatingInto')} items={a.rotating_into} tone="up" />
        <Bullets title={t('body.rotatingOutOf')} items={a.rotating_out_of} tone="down" />
      </div>
      <Chips label={t('body.watch')} items={a.watch_items} />
      <Chips label={t('body.caveats')} items={a.caveats} />
    </>
  );
}

// --- Narrative Radar -------------------------------------------------------

export function RadarBody({ data }: { readonly data: RadarAnalysisResponse }) {
  const { t } = useTranslation('narrative');
  const a = data.analysis;
  return (
    <>
      <p className="nrv-an__summary">{a.radar_read}</p>
      <ol className="nrv-an__rank">
        {a.ranking.map((r, i) => (
          <li key={`${r.name}-${i}`} className="nrv-an__rankrow">
            <span className="nrv-an__rankn">{i + 1}</span>
            <span className="nrv-sym nrv-an__ranksym">{r.name}</span>
            <StageBadge stage={r.stage} />
            <span className="nrv-an__rankwhy">{r.rationale}</span>
          </li>
        ))}
      </ol>
      <Chips label={t('body.emerging')} items={a.emerging} />
      <Chips label={t('body.fading')} items={a.fading} />
      <Chips label={t('body.caveats')} items={a.caveats} />
    </>
  );
}

export function NarrativeBody({ data }: { readonly data: NarrativeAnalysisResponse }) {
  const { t } = useTranslation('narrative');
  const a = data.analysis;
  return (
    <>
      <div className="nrv-an__verdict">
        <StageBadge stage={a.stage} />
        <Confidence value={a.confidence} />
      </div>
      <p className="nrv-an__summary">{a.summary}</p>
      <p className="nrv-an__metrics">{a.metrics_read}</p>
      <div className="nrv-an__cols">
        <Bullets title={t('body.tailwinds')} items={a.tailwinds} tone="up" />
        <Bullets title={t('body.headwinds')} items={a.headwinds} tone="down" />
      </div>
      <Chips label={t('body.caveats')} items={a.caveats} />
    </>
  );
}

// --- Suggested Portfolios --------------------------------------------------

export function PortfoliosBody({ data }: { readonly data: PortfoliosAnalysisResponse }) {
  const { t } = useTranslation('narrative');
  const a = data.analysis;
  return (
    <>
      <p className="nrv-an__summary">{a.portfolios_read}</p>
      {a.best_fit.trim() !== '' && (
        <div className="nrv-an__toppick">
          <span className="nrv-an__toppick-label">{t('body.bestFit')}</span>
          <span className="nrv-sym">{a.best_fit}</span>
        </div>
      )}
      <ol className="nrv-an__rank">
        {a.ranking.map((r, i) => (
          <li key={`${r.template}-${i}`} className="nrv-an__rankrow">
            <span className="nrv-an__rankn">{i + 1}</span>
            <span className="nrv-sym nrv-an__ranksym">{r.template}</span>
            <PortfolioVerdictBadge verdict={r.verdict} />
            <span className="nrv-an__rankwhy">{r.rationale}</span>
          </li>
        ))}
      </ol>
      <Chips label={t('body.caveats')} items={a.caveats} />
    </>
  );
}

export function PortfolioBody({ data }: { readonly data: PortfolioAnalysisResponse }) {
  const { t } = useTranslation('narrative');
  const a = data.analysis;
  return (
    <>
      <div className="nrv-an__verdict">
        <PortfolioVerdictBadge verdict={a.verdict} />
        <Confidence value={a.confidence} />
      </div>
      <p className="nrv-an__summary">{a.summary}</p>
      <p className="nrv-an__metrics">{a.construction_read}</p>
      <div className="nrv-an__cols">
        <Bullets title={t('body.strengths')} items={a.strengths} tone="up" />
        <Bullets title={t('body.concerns')} items={a.concerns} tone="down" />
      </div>
      <Chips label={t('body.caveats')} items={a.caveats} />
    </>
  );
}
