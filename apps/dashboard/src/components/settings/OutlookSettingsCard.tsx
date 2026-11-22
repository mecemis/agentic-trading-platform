// Outlook & news-synthesis preferences (localStorage — presentation prefs,
// not server state): fusion mode for the chart's expected-direction cone and
// the synthesis window/article caps.

import { useTranslation } from 'react-i18next';
import { useOutlookPrefs } from '@/hooks/useOutlookPrefs';
import {
  SYNTHESIS_ARTICLES_BOUNDS,
  SYNTHESIS_WINDOW_BOUNDS,
  type FusionMode,
} from '@/lib/outlookPrefs';

export function OutlookSettingsCard() {
  const { t } = useTranslation('settings');
  const { prefs, setPrefs } = useOutlookPrefs();

  return (
    <div className="card settings-card" data-testid="outlook-settings-card">
      <div className="settings-card__header">
        <span className="text-sm font-semibold text-secondary">{t('outlook.title')}</span>
      </div>

      <div className="settings-card__row">
        <label className="settings-card__label" htmlFor="outlook-fusion-mode">
          {t('outlook.fusion')}
        </label>
        <select
          id="outlook-fusion-mode"
          className="settings-card__select font-mono"
          value={prefs.fusionMode}
          onChange={(e) => setPrefs({ ...prefs, fusionMode: e.target.value as FusionMode })}
        >
          <option value="deterministic">deterministic</option>
          <option value="llm">llm</option>
        </select>
        <span className="text-xs text-muted">
          {prefs.fusionMode === 'deterministic' ? t('outlook.fusionDeterministic') : t('outlook.fusionLlm')}
        </span>
      </div>

      <div className="settings-card__row">
        <label className="settings-card__label" htmlFor="outlook-window-hours">
          {t('outlook.newsWindow')}
        </label>
        <input
          id="outlook-window-hours"
          type="number"
          className="settings-card__select font-mono"
          min={SYNTHESIS_WINDOW_BOUNDS.min}
          max={SYNTHESIS_WINDOW_BOUNDS.max}
          value={prefs.synthesisWindowHours}
          onChange={(e) => setPrefs({ ...prefs, synthesisWindowHours: Number(e.target.value) })}
        />
        <span className="text-xs text-muted">{t('outlook.newsWindowHint')}</span>
      </div>

      <div className="settings-card__row">
        <label className="settings-card__label" htmlFor="outlook-max-articles">
          {t('outlook.maxArticles')}
        </label>
        <input
          id="outlook-max-articles"
          type="number"
          className="settings-card__select font-mono"
          min={SYNTHESIS_ARTICLES_BOUNDS.min}
          max={SYNTHESIS_ARTICLES_BOUNDS.max}
          value={prefs.synthesisMaxArticles}
          onChange={(e) => setPrefs({ ...prefs, synthesisMaxArticles: Number(e.target.value) })}
        />
        <span className="text-xs text-muted">{t('outlook.maxArticlesHint')}</span>
      </div>

      <p className="text-xs text-muted">{t('outlook.note')}</p>
    </div>
  );
}
