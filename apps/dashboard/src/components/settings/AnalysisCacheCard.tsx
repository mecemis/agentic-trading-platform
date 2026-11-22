import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import {
  ANALYSIS_QUERY_ROOT,
  clearAnalysisCache,
  countAnalysisCache,
} from '@/components/narrative/analysis/analysisCache';

/**
 * Clears the persistent Narrative Intel AI-analysis cache. Those reads are kept
 * in this browser until re-run (no expiry); this wipes both the localStorage
 * copies and the in-memory React Query entries so the next run is fresh.
 */
export function AnalysisCacheCard() {
  const { t } = useTranslation('settings');
  const queryClient = useQueryClient();
  const [count, setCount] = useState(() => countAnalysisCache());
  const [cleared, setCleared] = useState(false);

  const handleClear = () => {
    clearAnalysisCache();
    queryClient.removeQueries({ queryKey: [ANALYSIS_QUERY_ROOT] });
    setCount(0);
    setCleared(true);
  };

  return (
    <div className="card settings-card" data-testid="analysis-cache-card">
      <div className="settings-card__header">
        <span className="text-sm font-semibold text-secondary">{t('cache.title')}</span>
        <span className="text-xs text-muted" data-testid="analysis-cache-count">
          {t('cache.count', { n: count })}
        </span>
      </div>

      <p className="text-xs text-muted">{t('cache.note')}</p>

      <div className="settings-card__actions">
        <button type="button" className="settings-card__btn" disabled={count === 0} onClick={handleClear}>
          {t('cache.clear')}
        </button>
        {cleared && count === 0 && <span className="text-xs text-green">{t('cache.cleared')}</span>}
      </div>
    </div>
  );
}
