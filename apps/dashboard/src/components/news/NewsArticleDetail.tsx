import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import { EmptyState, LoadingSpinner, StatusBadge } from '@/components/ui';
import {
  useCancelAnalysis,
  useNewsAnalysis,
  useNewsArticle,
  useNewsBackends,
  useRequestAnalysis,
  useSubmitAnalysisFeedback,
  useSubmitMappingFeedback,
} from '@/hooks/useNews';
import { AiPickSelects, resolvePick, type AiPick } from '@/components/narrative/analysis/AiPickSelects';
import {
  contentStatusNote,
  DIRECTION_BADGE,
  directionLabel,
  formatArticleAge,
  horizonLabel,
  RELEVANCE_BADGE,
  relevanceLabel,
} from '@/lib/newsFormat';
import type { NewsAiAnalysisResult, NewsAnalysisSummary, NewsFeedbackVerdict } from '@/types/news';

interface Props {
  readonly articleId: string;
  readonly onClose: () => void;
}

/** Article detail modal: attribution, body, mappings, manual AI analysis. */
export function NewsArticleDetail({ articleId, onClose }: Props) {
  const { t } = useTranslation(['news', 'common']);
  const queryClient = useQueryClient();
  const articleQuery = useNewsArticle(articleId);
  const article = articleQuery.data;

  // The analysis being tracked: a freshly-requested one wins, else the latest stored.
  const [requestedId, setRequestedId] = useState<string | null>(null);
  const latestStored = article?.analyses[0] ?? null;
  const activeId = requestedId ?? latestStored?.analysis_id ?? null;
  const analysisQuery = useNewsAnalysis(activeId);
  const analysis: NewsAnalysisSummary | null = analysisQuery.data ?? latestStored;

  const requestAnalysis = useRequestAnalysis(articleId);
  const cancelAnalysis = useCancelAnalysis(articleId);
  const mappingFeedback = useSubmitMappingFeedback(articleId);
  const analysisFeedback = useSubmitAnalysisFeedback(articleId);

  // Source and model start from the news-analysis job's own pick. Untouched,
  // the window sends neither, so the job decides; a pick here applies to
  // analyses requested from THIS window only.
  const backends = useNewsBackends('analysis').data;
  const [picked, setPicked] = useState<AiPick>({ backend: undefined, model: undefined });

  const mappingVerdict = (asset: string): NewsFeedbackVerdict | null =>
    article?.feedback.find((f) => f.target === 'mapping' && f.asset === asset)?.verdict ?? null;
  const analysisVerdict: NewsFeedbackVerdict | null =
    (analysis !== null &&
      article?.feedback.find((f) => f.target === 'analysis' && f.analysis_id === analysis.analysis_id)
        ?.verdict) ||
    null;

  // When a tracked analysis reaches a terminal state, refresh article + list.
  const status = analysis?.status;
  useEffect(() => {
    if (status === 'completed' || status === 'failed') {
      void queryClient.invalidateQueries({ queryKey: ['news-article', articleId] });
      void queryClient.invalidateQueries({ queryKey: ['news-articles'] });
    }
  }, [status, articleId, queryClient]);

  const contentNote = article !== undefined ? contentStatusNote(article.content_status) : '';

  return (
    <div className="news-modal__overlay" role="dialog" aria-modal="true" onClick={onClose}>
      <div className="news-modal" data-testid="news-modal" onClick={(e) => e.stopPropagation()}>
        <button type="button" className="news-modal__close" onClick={onClose} aria-label={t('common:actions.close')}>
          ✕
        </button>

        {articleQuery.isLoading && <LoadingSpinner size="md" />}
        {articleQuery.isError && (
          <EmptyState
            title={t('detail.failedToLoad')}
            message={articleQuery.error instanceof Error ? articleQuery.error.message : t('panel.unknownError')}
          />
        )}

        {article !== undefined && (
          <>
            <h3 className="news-modal__title">{article.title}</h3>
            <div className="news-modal__meta text-xs text-muted">
              <span>{article.publisher || t('detail.unknownPublisher')}</span>
              <span>{t('detail.agoSuffix', { age: formatArticleAge(article.published_at, article.published_at_precision) })}</span>
              <span>{t('detail.indexedVia', { source: article.source })}</span>
              <a href={article.canonical_url} target="_blank" rel="noopener noreferrer">
                {t('detail.openOriginal')}
              </a>
            </div>

            <div className="news-modal__assets">
              {[...new Set(article.assets.map((a) => a.asset))].map((asset) => {
                const verdict = mappingVerdict(asset);
                return (
                  <span key={asset} className="news-feedback__asset" data-testid={`asset-group-${asset}`}>
                    {article.assets
                      .filter((a) => a.asset === asset)
                      .map((a) => (
                        <StatusBadge
                          key={a.relevance}
                          status={verdict === 'incorrect' ? 'muted' : RELEVANCE_BADGE[a.relevance]}
                          label={`${a.asset} · ${relevanceLabel(a.relevance)}`}
                        />
                      ))}
                    <button
                      type="button"
                      className={`news-feedback__btn${verdict === 'correct' ? ' news-feedback__btn--active' : ''}`}
                      title={t('detail.mappingCorrect', { asset })}
                      aria-label={t('detail.mappingCorrect', { asset })}
                      disabled={mappingFeedback.isPending}
                      onClick={() => mappingFeedback.mutate({ asset, verdict: 'correct' })}
                    >
                      ✓
                    </button>
                    <button
                      type="button"
                      className={`news-feedback__btn${verdict === 'incorrect' ? ' news-feedback__btn--active' : ''}`}
                      title={t('detail.mappingWrong', { asset })}
                      aria-label={t('detail.mappingWrong', { asset })}
                      disabled={mappingFeedback.isPending}
                      onClick={() => mappingFeedback.mutate({ asset, verdict: 'incorrect' })}
                    >
                      ✕
                    </button>
                    {verdict === 'incorrect' && (
                      <span className="text-xs text-muted">{t('detail.flaggedWrong')}</span>
                    )}
                  </span>
                );
              })}
            </div>

            {contentNote !== '' && <p className="news-modal__note text-xs text-muted">{contentNote}</p>}
            {article.body !== '' && <div className="news-modal__body">{article.body}</div>}

            <div className="news-modal__analysis-header">
              <span className="text-sm font-semibold text-secondary">{t('detail.aiAnalysis')}</span>
              {analysis !== null && <StatusBadge status={badgeFor(analysis.status)} label={analysis.status} />}
              {backends !== undefined && backends.backends.length > 1 && (
                <AiPickSelects
                  backends={backends}
                  backend={picked.backend}
                  onBackendChange={(backend) => setPicked({ backend, model: undefined })}
                  model={picked.model}
                  onModelChange={(model) => setPicked({ ...picked, model })}
                  disabled={requestAnalysis.isPending || status === 'queued' || status === 'running'}
                  className="news-modal__source-select text-xs font-mono"
                />
              )}
              <button
                type="button"
                className="news-modal__analyze-btn"
                disabled={requestAnalysis.isPending || status === 'queued' || status === 'running'}
                onClick={() =>
                  requestAnalysis.mutate(resolvePick(backends, picked.backend, picked.model), {
                    onSuccess: (a) => setRequestedId(a.analysis_id),
                  })
                }
                data-testid="analyze-button"
              >
                {status === 'queued' || status === 'running' ? t('detail.analyzing') : t('detail.analyzeWithAi')}
              </button>
              {analysis !== null && (status === 'queued' || status === 'running') && (
                <button
                  type="button"
                  className="news-modal__cancel-btn"
                  disabled={cancelAnalysis.isPending}
                  onClick={() => cancelAnalysis.mutate(analysis.analysis_id)}
                  data-testid="cancel-analysis-button"
                >
                  {cancelAnalysis.isPending ? t('detail.cancelling') : t('common:actions.cancel')}
                </button>
              )}
            </div>

            {requestAnalysis.isError && (
              <p className="text-xs" style={{ color: 'var(--color-red)' }}>
                {requestAnalysis.error instanceof Error ? requestAnalysis.error.message : t('detail.requestFailed')}
              </p>
            )}

            {cancelAnalysis.isError && (
              <p className="text-xs" style={{ color: 'var(--color-red)' }}>
                {cancelAnalysis.error instanceof Error ? cancelAnalysis.error.message : t('detail.cancelFailed')}
              </p>
            )}

            {analysis !== null && analysis.status === 'failed' && (
              <p className="text-xs" style={{ color: 'var(--color-red)' }}>
                {t('detail.analysisFailed', { error: analysis.error || t('detail.unknownError') })}
              </p>
            )}

            {/* `!= null` (not `!== null`): the queue/202 payload historically
                omitted `result`, and rendering with `undefined` white-screens
                the whole app. Guard against both null and undefined forever. */}
            {analysis !== null && analysis.result != null && (
              <AnalysisResultView
                result={analysis.result}
                modelId={analysis.model_id}
                backend={analysis.backend ?? null}
              />
            )}

            {analysis !== null && analysis.status === 'completed' && (
              <div className="news-feedback__analysis" data-testid="analysis-feedback">
                <span className="text-xs text-muted">{t('detail.directionRight')}</span>
                <button
                  type="button"
                  className={`news-feedback__btn${analysisVerdict === 'correct' ? ' news-feedback__btn--active' : ''}`}
                  aria-label={t('detail.right')}
                  disabled={analysisFeedback.isPending}
                  onClick={() =>
                    analysisFeedback.mutate({ analysisId: analysis.analysis_id, verdict: 'correct' })
                  }
                >
                  {t('detail.right')}
                </button>
                <button
                  type="button"
                  className={`news-feedback__btn${analysisVerdict === 'incorrect' ? ' news-feedback__btn--active' : ''}`}
                  aria-label={t('detail.wrong')}
                  disabled={analysisFeedback.isPending}
                  onClick={() =>
                    analysisFeedback.mutate({ analysisId: analysis.analysis_id, verdict: 'incorrect' })
                  }
                >
                  {t('detail.wrong')}
                </button>
                {analysisVerdict !== null && (
                  <span className="text-xs text-muted">{t('detail.recorded', { verdict: analysisVerdict })}</span>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}

function badgeFor(status: NewsAnalysisSummary['status']): string {
  if (status === 'completed') return 'healthy';
  if (status === 'failed') return 'critical';
  if (status === 'cancelled') return 'muted';
  return 'pending';
}

function AnalysisResultView({
  result,
  modelId,
  backend,
}: {
  readonly result: NewsAiAnalysisResult;
  readonly modelId: string;
  readonly backend: string | null;
}) {
  const { t } = useTranslation('news');
  return (
    <div className="news-analysis" data-testid="analysis-result">
      <p className="news-analysis__summary">{result.summary}</p>

      {result.article_facts.length > 0 && (
        <AnalysisList title={t('detail.facts')} items={result.article_facts} />
      )}

      {result.primary_assets.map((impact) => (
        <div key={`${impact.symbol}-${impact.relationship}`} className="news-analysis__asset">
          <div className="news-analysis__asset-header">
            <span className="font-semibold">{impact.symbol}</span>
            <StatusBadge status={DIRECTION_BADGE[impact.direction]} label={directionLabel(impact.direction)} />
            <span className="text-xs text-muted">
              {t('detail.confMeta', {
                pct: (impact.confidence * 100).toFixed(0),
                horizon: horizonLabel(impact.impact_horizon),
                vol: impact.expected_volatility,
                relevance: relevanceLabel(impact.relationship),
              })}
            </span>
          </div>
          <p className="text-sm">{impact.reasoning}</p>
          {impact.supporting_evidence.length > 0 && (
            <AnalysisList title={t('detail.supportingEvidence')} items={impact.supporting_evidence} />
          )}
          {impact.counterarguments.length > 0 && (
            <AnalysisList title={t('detail.counterarguments')} items={impact.counterarguments} />
          )}
          {impact.invalidation_conditions.length > 0 && (
            <AnalysisList title={t('detail.invalidationConditions')} items={impact.invalidation_conditions} />
          )}
        </div>
      ))}

      {result.risk_flags.length > 0 && (
        <div className="news-analysis__flags">
          {result.risk_flags.map((flag) => (
            <StatusBadge key={flag} status="warning" label={flag.replaceAll('_', ' ')} />
          ))}
        </div>
      )}

      <p className="news-analysis__disclaimer text-xs text-muted">
        {result.disclaimer}
        {t('detail.modelMeta', { model: modelId })}
        {backend !== null && t('detail.sourceMeta', { backend })}
      </p>
    </div>
  );
}

function AnalysisList({ title, items }: { readonly title: string; readonly items: readonly string[] }) {
  return (
    <div className="news-analysis__list">
      <span className="text-xs font-semibold text-secondary">{title}</span>
      <ul>
        {items.map((item) => (
          <li key={item} className="text-sm">
            {item}
          </li>
        ))}
      </ul>
    </div>
  );
}
