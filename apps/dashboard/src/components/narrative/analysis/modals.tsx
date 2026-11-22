import { useTranslation } from 'react-i18next';
import { narrativeAnalysisApi } from '@/api/narrativeAnalysis';
import type { AnalysisBackends } from '@/types/narrative';
import { AnalysisModalShell } from './AnalysisModalShell';
import { FlowBody, NarrativeBody, PortfolioBody, PortfoliosBody, RadarBody } from './bodies';

export interface ModalControlProps {
  readonly backends: AnalysisBackends | undefined;
  readonly backend: string | undefined;
  readonly onBackendChange: (backend: string) => void;
  readonly onClose: () => void;
}

/** Capital Flows: one bulk regime + rotation read. */
export function FlowAnalysisModal({ backends, backend, onBackendChange, onClose }: ModalControlProps) {
  const { t } = useTranslation('narrative');
  return (
    <AnalysisModalShell
      title={t('modal.flowTitle')}
      queryKey={['narrative-analysis', 'flows']}
      queryFn={() => narrativeAnalysisApi.analyzeFlows(backend)}
      backends={backends}
      backend={backend}
      onBackendChange={onBackendChange}
      onClose={onClose}
      renderBody={(data) => <FlowBody data={data} />}
    />
  );
}

export type RadarModalProps = ModalControlProps &
  ({ readonly mode: 'radar' } | { readonly mode: 'narrative'; readonly narrativeId: string; readonly name: string | null });

/** Narrative Radar: bulk narrative-rotation read, or one narrative drill-down. */
export function RadarAnalysisModal(props: RadarModalProps) {
  const { t } = useTranslation('narrative');
  const { backends, backend, onBackendChange, onClose } = props;
  if (props.mode === 'narrative') {
    const { narrativeId, name } = props;
    return (
      <AnalysisModalShell
        title={`AI · ${name ?? narrativeId}`}
        queryKey={['narrative-analysis', 'narrative', narrativeId]}
        queryFn={() => narrativeAnalysisApi.analyzeNarrative(narrativeId, backend)}
        backends={backends}
        backend={backend}
        onBackendChange={onBackendChange}
        onClose={onClose}
        renderBody={(data) => <NarrativeBody data={data} />}
      />
    );
  }
  return (
    <AnalysisModalShell
      title={t('modal.radarTitle')}
      queryKey={['narrative-analysis', 'radar']}
      queryFn={() => narrativeAnalysisApi.analyzeRadar(backend)}
      backends={backends}
      backend={backend}
      onBackendChange={onBackendChange}
      onClose={onClose}
      renderBody={(data) => <RadarBody data={data} />}
    />
  );
}

export type PortfolioModalProps = ModalControlProps &
  ({ readonly mode: 'portfolios' } | { readonly mode: 'template'; readonly template: string });

/** Suggested Portfolios: bulk compare read, or one template construction read. */
export function PortfolioAnalysisModal(props: PortfolioModalProps) {
  const { t } = useTranslation('narrative');
  const { backends, backend, onBackendChange, onClose } = props;
  if (props.mode === 'template') {
    const { template } = props;
    return (
      <AnalysisModalShell
        title={`AI · ${template}`}
        queryKey={['narrative-analysis', 'portfolio', template]}
        queryFn={() => narrativeAnalysisApi.analyzePortfolio(template, backend)}
        backends={backends}
        backend={backend}
        onBackendChange={onBackendChange}
        onClose={onClose}
        renderBody={(data) => <PortfolioBody data={data} />}
      />
    );
  }
  return (
    <AnalysisModalShell
      title={t('modal.portfoliosTitle')}
      queryKey={['narrative-analysis', 'portfolios']}
      queryFn={() => narrativeAnalysisApi.analyzePortfolios(backend)}
      backends={backends}
      backend={backend}
      onBackendChange={onBackendChange}
      onClose={onClose}
      renderBody={(data) => <PortfoliosBody data={data} />}
    />
  );
}
