// Multi-article news synthesis modal — wraps the generic AnalysisModalShell
// (manual run, permanent cache, backend dropdown). `onResult` lets the Markets
// page feed fresh syntheses into the fused outlook without re-reading caches.

import { useTranslation } from 'react-i18next';
import { AnalysisModalShell } from '@/components/narrative/analysis/AnalysisModalShell';
import { Bullets, Confidence } from '@/components/narrative/analysis/primitives';
import { StatusBadge } from '@/components/ui';
import { newsSynthesisApi } from '@/api/newsSynthesis';
import { DIRECTION_BADGE, directionLabel } from '@/lib/newsFormat';
import { useNewsBackends } from '@/hooks/useNews';
import type { NewsSynthesisResponse } from '@/types/newsSynthesis';

/** React Query key root for syntheses (also the localStorage cache prefix). */
export const NEWS_SYNTHESIS_QUERY_ROOT = 'news-synthesis';

interface Props {
  readonly symbol: string;
  readonly windowHours: number;
  readonly maxArticles: number;
  readonly backend: string | undefined;
  readonly onBackendChange: (backend: string) => void;
  readonly onClose: () => void;
  readonly onResult?: (result: NewsSynthesisResponse) => void;
}

function Body({ data }: { readonly data: NewsSynthesisResponse }) {
  const { t } = useTranslation('news');
  const a = data.analysis;
  return (
    <>
      <div className="nrv-an__verdict-row">
        <StatusBadge status={DIRECTION_BADGE[a.direction] ?? 'unknown'} label={directionLabel(a.direction)} size="sm" />
        <Confidence value={a.confidence} />
        <span className="text-xs text-muted">
          {t('synthesis.meta', { articles: data.article_count, hours: data.window_hours, analyzed: data.analyzed_count })}
        </span>
      </div>
      <p className="nrv-an__summary">{a.summary}</p>
      <div className="nrv-an__cols">
        <Bullets title={t('synthesis.keyDrivers')} items={[...a.key_drivers]} tone="up" />
        <Bullets title={t('synthesis.riskEvents')} items={[...a.risk_events]} tone="down" />
      </div>
      {a.discounted.length > 0 && (
        <div className="nrv-an__col">
          <h4 className="nrv-an__h">{t('synthesis.discounted')}</h4>
          <ul className="nrv-an__list">
            {a.discounted.map((item, i) => (
              <li key={i}>{item}</li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

export function NewsSynthesisModal({
  symbol,
  windowHours,
  maxArticles,
  backend,
  onBackendChange,
  onClose,
  onResult,
}: Props) {
  const { t } = useTranslation('news');
  // The news summary is its own AI job, with its own pick in Settings.
  const backends = useNewsBackends('synthesis').data;
  const asset = symbol.split('-')[0];
  return (
    <AnalysisModalShell<NewsSynthesisResponse>
      title={t('synthesis.title', { asset, hours: windowHours })}
      queryKey={[NEWS_SYNTHESIS_QUERY_ROOT, asset, windowHours, maxArticles]}
      queryFn={async (pick) => {
        const result = await newsSynthesisApi.synthesize({
          symbol,
          windowHours,
          maxArticles,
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
