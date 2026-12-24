// LLM fusion modal (fusionMode: 'llm') — sends the cached component reads to
// the server for one small structured fusion call. Wraps the generic
// AnalysisModalShell (manual run, permanent cache, backend dropdown).

import { useTranslation } from 'react-i18next';
import { AnalysisModalShell } from '@/components/narrative/analysis/AnalysisModalShell';
import { Bullets, Confidence } from '@/components/narrative/analysis/primitives';
import { StatusBadge } from '@/components/ui';
import { marketAnalysisApi } from '@/api/marketAnalysis';
import { DIRECTION_BADGE, directionLabel, horizonLabel } from '@/lib/newsFormat';
import type { AnalysisBackends } from '@/types/narrative';
import type { FuseOutlookResponse } from '@/types/marketAnalysis';

/** React Query key root for LLM fusions (also the localStorage cache prefix). */
export const OUTLOOK_FUSE_QUERY_ROOT = 'outlook-fuse';

interface Props {
  readonly symbol: string;
  readonly exchange: string;
  readonly technical: object | null;
  readonly news: object | null;
  readonly bias: object | null;
  readonly lastClose: number | null;
  readonly backends: AnalysisBackends | undefined;
  readonly backend: string | undefined;
  readonly onBackendChange: (backend: string) => void;
  readonly onClose: () => void;
  readonly onResult?: (result: FuseOutlookResponse) => void;
}

function Body({ data }: { readonly data: FuseOutlookResponse }) {
  const { t } = useTranslation('markets');
  const a = data.analysis;
  return (
    <>
      <div className="nrv-an__verdict-row">
        <StatusBadge status={DIRECTION_BADGE[a.direction] ?? 'unknown'} label={directionLabel(a.direction)} size="sm" />
        <Confidence value={a.confidence} />
        <span className="text-xs text-muted">{t('aiModal.horizon', { horizon: horizonLabel(a.horizon) })}</span>
        <span className="text-xs text-muted">{t('aiModal.components', { list: data.components.join(' + ') })}</span>
      </div>
      <p className="nrv-an__summary">{a.rationale}</p>
      <div className="nrv-an__cols">
        <Bullets title={t('aiModal.agreements')} items={[...a.agreements]} tone="up" />
        <Bullets title={t('aiModal.conflicts')} items={[...a.conflicts]} tone="down" />
      </div>
    </>
  );
}

export function OutlookFuseModal({
  symbol,
  exchange,
  technical,
  news,
  bias,
  lastClose,
  backends,
  backend,
  onBackendChange,
  onClose,
  onResult,
}: Props) {
  const { t } = useTranslation('markets');
  return (
    <AnalysisModalShell<FuseOutlookResponse>
      title={t('aiModal.fuseTitle', { symbol })}
      queryKey={[OUTLOOK_FUSE_QUERY_ROOT, symbol]}
      queryFn={async (pick) => {
        const result = await marketAnalysisApi.fuse({
          symbol,
          exchange,
          backend: pick.backend,
          model: pick.model,
          technical,
          news,
          bias,
          lastClose,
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
