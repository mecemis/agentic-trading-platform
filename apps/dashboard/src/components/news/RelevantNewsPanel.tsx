import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { NewsArticleDetail } from '@/components/news/NewsArticleDetail';
import { EmptyState, LoadingSpinner, StatusBadge } from '@/components/ui';
import { useNewsArticles } from '@/hooks/useNews';
import { formatArticleAge, RELEVANCE_BADGE, relevanceLabel } from '@/lib/newsFormat';
import type { NewsArticleListItem } from '@/types/news';
import { NewsDisabledError } from '@/api/newsErrors';

interface Props {
  readonly symbol: string;
  /** Chart-marker overlay state (owned by the page via the `news` URL param). */
  readonly showMarkers?: boolean;
  readonly onShowMarkersChange?: (next: boolean) => void;
  /** Opens the news-synthesis modal (owned by the page); undefined hides the button. */
  readonly onSynthesize?: () => void;
  readonly synthesisAvailable?: boolean;
}

/**
 * "Relevant News" for the selected chart pair. Research/operator tooling only:
 * articles come from the news schema (Finviz-indexed), AI analysis is manual.
 */
export function RelevantNewsPanel({
  symbol,
  showMarkers,
  onShowMarkersChange,
  onSynthesize,
  synthesisAvailable,
}: Props) {
  const { t } = useTranslation('news');
  const [open, setOpen] = useState(true);
  const [includeBroad, setIncludeBroad] = useState(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const asset = symbol.split('-')[0];
  const articlesQuery = useNewsArticles({ symbol, includeBroad, enabled: open });
  const articles = articlesQuery.data?.articles ?? [];

  return (
    <div className="news-panel" data-testid="news-panel">
      <div className="news-panel__header">
        <button
          type="button"
          className="news-panel__toggle"
          onClick={() => setOpen((v) => !v)}
          data-testid="news-toggle"
        >
          {open ? '▾' : '▸'} {t('panel.relevantNews', { asset })}
        </button>
        {open && (
          <>
            <label className="news-panel__broad">
              <input
                type="checkbox"
                checked={includeBroad}
                onChange={(e) => setIncludeBroad(e.target.checked)}
              />
              {t('panel.includeBroad')}
            </label>
            {onShowMarkersChange !== undefined && (
              <label className="news-panel__broad">
                <input
                  type="checkbox"
                  checked={showMarkers ?? false}
                  onChange={(e) => onShowMarkersChange(e.target.checked)}
                />
                {t('panel.chartMarkers')}
              </label>
            )}
            <span className="news-panel__count text-xs text-muted">
              {articlesQuery.isLoading ? t('panel.loading') : t('panel.articleCount', { n: articles.length })}
            </span>
            {onSynthesize !== undefined && (
              <button
                type="button"
                className="nrv-an__bulk-btn"
                disabled={synthesisAvailable === false}
                title={
                  synthesisAvailable === false ? t('panel.aiUnavailable') : t('panel.synthesizeTitle', { asset })
                }
                onClick={onSynthesize}
                data-testid="news-synthesize-button"
              >
                {t('panel.synthesize')}
              </button>
            )}
          </>
        )}
      </div>

      {open && (
        <div className="news-panel__body">
          {articlesQuery.isLoading && <LoadingSpinner size="sm" />}

          {articlesQuery.error instanceof NewsDisabledError && (
            <EmptyState title={t('panel.offTitle')} message={t('panel.offMsg')} />
          )}

          {articlesQuery.isError && !(articlesQuery.error instanceof NewsDisabledError) && (
            <EmptyState
              title={t('panel.unavailableTitle')}
              message={articlesQuery.error instanceof Error ? articlesQuery.error.message : t('panel.unknownError')}
            />
          )}

          {!articlesQuery.isLoading && !articlesQuery.isError && articles.length === 0 && (
            <EmptyState title={t('panel.noNews')} message={t('panel.noNewsMsg', { asset })} />
          )}

          {articles.length > 0 && (
            <ul className="news-list" data-testid="news-list">
              {articles.map((article) => (
                <NewsRow key={article.article_id} article={article} onSelect={setSelectedId} />
              ))}
            </ul>
          )}
        </div>
      )}

      {selectedId !== null && (
        <NewsArticleDetail articleId={selectedId} onClose={() => setSelectedId(null)} />
      )}
    </div>
  );
}

function NewsRow({
  article,
  onSelect,
}: {
  readonly article: NewsArticleListItem;
  readonly onSelect: (id: string) => void;
}) {
  const { t } = useTranslation('news');
  const relevance = article.relevance ?? 'direct';
  return (
    <li className="news-list__row">
      <span className="news-list__age text-xs text-muted">
        {formatArticleAge(article.published_at, article.published_at_precision)}
      </span>
      <button
        type="button"
        className="news-list__title"
        onClick={() => onSelect(article.article_id)}
        title={article.title}
      >
        {article.title}
      </button>
      <span className="news-list__publisher text-xs text-muted">{article.publisher || article.source}</span>
      <span className="news-list__badges">
        {(article.cluster_size ?? 1) > 1 && (
          <StatusBadge status="shadow" label={t('panel.sources', { n: article.cluster_size })} />
        )}
        <StatusBadge status={RELEVANCE_BADGE[relevance]} label={relevanceLabel(relevance)} />
        {article.analysis_status !== null && (
          <StatusBadge
            status={
              article.analysis_status === 'completed'
                ? 'shadow'
                : article.analysis_status === 'failed'
                  ? 'critical'
                  : article.analysis_status === 'cancelled'
                    ? 'muted'
                    : 'pending'
            }
            label={article.analysis_status === 'completed' ? t('panel.ai') : t('panel.aiStatus', { status: article.analysis_status })}
          />
        )}
      </span>
    </li>
  );
}
