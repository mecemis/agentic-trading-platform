import { useTranslation } from 'react-i18next';
import { narrativeAnalysisApi } from '@/api/narrativeAnalysis';
import type { AnalysisBackends } from '@/types/narrative';
import { AnalysisModalShell } from './analysis/AnalysisModalShell';
import { MarketBody, TokenBody } from './analysis/bodies';

interface Props {
  readonly mode: 'token' | 'market';
  readonly tokenId?: string;
  readonly symbol?: string | null;
  readonly backends: AnalysisBackends | undefined;
  readonly backend: string | undefined;
  readonly onBackendChange: (backend: string) => void;
  readonly onClose: () => void;
}

/**
 * Opportunities AI reads: per-token due-diligence and the bulk 'most logical now'
 * ranking. Thin wrapper over the shared {@link AnalysisModalShell}.
 */
export function OpportunityAnalysisModal({ mode, tokenId, symbol, backends, backend, onBackendChange, onClose }: Props) {
  const { t } = useTranslation('narrative');
  if (mode === 'token') {
    const id = tokenId ?? '';
    return (
      <AnalysisModalShell
        title={t('modal.dueDiligenceTitle', { symbol: symbol ?? tokenId })}
        queryKey={['narrative-analysis', 'token', id]}
        queryFn={(pick) => narrativeAnalysisApi.analyzeToken(id, pick.backend, pick.model)}
        backends={backends}
        backend={backend}
        onBackendChange={onBackendChange}
        onClose={onClose}
        renderBody={(data) => <TokenBody data={data} />}
      />
    );
  }
  return (
    <AnalysisModalShell
      title={t('modal.mostLogicalTitle')}
      queryKey={['narrative-analysis', 'market']}
      queryFn={(pick) => narrativeAnalysisApi.analyzeMarket(pick.backend, pick.model)}
      backends={backends}
      backend={backend}
      onBackendChange={onBackendChange}
      onClose={onClose}
      renderBody={(data) => <MarketBody data={data} />}
    />
  );
}
