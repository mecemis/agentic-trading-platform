// Per-pair AI analysis modal — wraps the generic AnalysisModalShell (manual
// run, permanent cache, backend dropdown) with the market-analysis fetch and
// body. `onResult` lets the Markets page mirror fresh results onto the chart
// (the "AI levels" overlay) without re-reading the query cache.

import { useTranslation } from 'react-i18next';
import { AnalysisModalShell } from '@/components/narrative/analysis/AnalysisModalShell';
import { Bullets, Confidence } from '@/components/narrative/analysis/primitives';
import { StatusBadge } from '@/components/ui';
import { marketAnalysisApi } from '@/api/marketAnalysis';
import { DIRECTION_BADGE, directionLabel, horizonLabel } from '@/lib/newsFormat';
import { fmtQty } from '@/lib/format';
import type { AnalysisBackends } from '@/types/narrative';
import type { AiPriceLevel, PairAnalysisResponse } from '@/types/marketAnalysis';

/** React Query key root for pair analyses (also the localStorage cache prefix). */
export const PAIR_ANALYSIS_QUERY_ROOT = 'market-analysis';

interface Props {
  readonly symbol: string;
  readonly exchange: string;
  readonly interval: string;
  readonly backends: AnalysisBackends | undefined;
  readonly backend: string | undefined;
  readonly onBackendChange: (backend: string) => void;
  readonly onClose: () => void;
  readonly onResult?: (result: PairAnalysisResponse) => void;
}

function LevelList({ title, levels, tone }: { title: string; levels: readonly AiPriceLevel[]; tone: 'up' | 'down' }) {
  if (levels.length === 0) return null;
  return (
    <div className="nrv-an__col">
      <h4 className={`nrv-an__h ${tone === 'up' ? 'text-green' : 'text-red'}`}>{title}</h4>
      <ul className="nrv-an__list">
        {levels.map((level, i) => (
          <li key={i}>
            <span className="font-mono">{fmtQty(level.price)}</span> ({level.importance}) —{' '}
            {level.rationale}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Body({ data }: { readonly data: PairAnalysisResponse }) {
  const { t } = useTranslation('markets');
  const a = data.analysis;
  return (
    <>
      <div className="nrv-an__verdict-row">
        <StatusBadge status={DIRECTION_BADGE[a.direction] ?? 'unknown'} label={directionLabel(a.direction)} size="sm" />
        <Confidence value={a.confidence} />
        <span className="text-xs text-muted">{t('aiModal.horizon', { horizon: horizonLabel(a.horizon) })}</span>
        <span className="text-xs text-muted">
          {t('aiModal.lastCloseMeta', { price: fmtQty(data.last_close), n: data.news_count })}
          {' · '}
          {data.levels_included ? t('aiModal.levelsIncluded') : t('aiModal.levelsUnavailable')}
        </span>
      </div>
      <p className="nrv-an__summary">{a.summary}</p>
      <p className="text-sm">
        <strong>{t('aiModal.technical')}</strong> {a.technical_read}
      </p>
      {a.news_read !== '' && (
        <p className="text-sm">
          <strong>{t('aiModal.news')}</strong> {a.news_read}
        </p>
      )}
      <div className="nrv-an__cols">
        <LevelList title={t('aiModal.keySupports')} levels={a.key_supports} tone="up" />
        <LevelList title={t('aiModal.keyResistances')} levels={a.key_resistances} tone="down" />
      </div>
      {a.zones.length > 0 && (
        <div className="nrv-an__col">
          <h4 className="nrv-an__h">{t('aiModal.watchZones')}</h4>
          <ul className="nrv-an__list">
            {a.zones.map((zone, i) => (
              <li key={i}>
                {zone.kind}: <span className="font-mono">{fmtQty(zone.low)}</span>–
                <span className="font-mono">{fmtQty(zone.high)}</span> — {zone.rationale}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="nrv-an__cols">
        <Bullets title={t('aiModal.catalysts')} items={a.catalysts} tone="up" />
        <Bullets title={t('aiModal.risks')} items={a.risks} tone="down" />
      </div>
      <p className="text-sm">
        <strong>{t('aiModal.invalidation')}</strong> {a.invalidation}
      </p>
    </>
  );
}

export function MarketAnalysisModal({
  symbol,
  exchange,
  interval,
  backends,
  backend,
  onBackendChange,
  onClose,
  onResult,
}: Props) {
  const { t } = useTranslation('markets');
  return (
    <AnalysisModalShell<PairAnalysisResponse>
      title={t('aiModal.analysisTitle', { symbol, interval })}
      queryKey={[PAIR_ANALYSIS_QUERY_ROOT, symbol, exchange, interval]}
      queryFn={async (pick) => {
        const result = await marketAnalysisApi.analyzePair({
          symbol,
          exchange,
          interval,
          backend: pick.backend,
          model: pick.model,
        });
        onResult?.(result);
        return result;
      }}
      backends={backends}
      backend={backend}
      onBackendChange={onBackendChange}
      onClose={onClose}
      renderBody={(data) => <Body data={data} />}
    />
  );
}
