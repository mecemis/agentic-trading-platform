import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { StatusBadge } from '@/components/ui';
import { api, type ResearchControl } from '@/api/client';

/**
 * Operator control for the advisory LLM research service (shadow-only).
 * Toggle on/off (pauses classification) and switch the local model. Changes
 * persist server-side (research.control) and are audited.
 */
export function ResearchControlCard() {
  const { t } = useTranslation(['settings', 'common']);
  const [control, setControl] = useState<ResearchControl | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    api
      .getResearchControl()
      .then((c) => { if (active) setControl(c); })
      .catch((e: unknown) => { if (active) setError(e instanceof Error ? e.message : t('research.failedToLoad')); });
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one-shot fetch; t is stable enough for the fallback
  }, []);

  const update = async (body: { enabled?: boolean; model?: string }) => {
    setBusy(true);
    setError(null);
    try {
      setControl(await api.setResearchControl(body));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : t('research.updateFailed'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card">
      <span className="text-sm font-semibold text-secondary" style={{ display: 'block', marginBottom: 16 }}>
        {t('research.title')}
      </span>

      {control === null && error === null && <span className="text-sm text-muted">{t('common:states.loading')}</span>}
      {error !== null && <span className="text-sm" style={{ color: 'var(--color-red)' }}>{error}</span>}

      {control !== null && (
        <div className="flex items-center gap-4" style={{ flexWrap: 'wrap' }}>
          <div className="flex items-center gap-2">
            <span className="text-xs text-muted">{t('research.status')}</span>
            <StatusBadge
              status={control.enabled ? 'healthy' : 'suspended'}
              label={control.enabled ? t('research.on') : t('research.off')}
            />
          </div>

          <button
            className="btn"
            disabled={busy}
            onClick={() => update({ enabled: !control.enabled })}
            style={{
              padding: '8px 18px',
              fontSize: 'var(--text-sm)',
              fontWeight: 'var(--weight-semibold)',
              color: '#fff',
              background: control.enabled ? 'var(--color-red)' : 'var(--color-green, #16a34a)',
              border: 'none',
              borderRadius: 'var(--radius-md)',
              cursor: busy ? 'not-allowed' : 'pointer',
              opacity: busy ? 0.6 : 1,
            }}
          >
            {control.enabled ? t('research.turnOff') : t('research.turnOn')}
          </button>

          <div className="flex items-center gap-2">
            <span className="text-xs text-muted">{t('research.model')}</span>
            <select
              value={control.model}
              disabled={busy}
              onChange={(e) => update({ model: e.target.value })}
              className="text-sm font-mono"
              style={{
                padding: '6px 10px',
                borderRadius: 'var(--radius-md)',
                background: 'var(--color-bg-alt, #1a1a1a)',
                color: 'var(--color-text-primary, #fff)',
                border: '1px solid var(--color-border, #333)',
                cursor: busy ? 'not-allowed' : 'pointer',
              }}
            >
              {control.allowed_models.map((m) => (
                <option key={m} value={m}>{m}</option>
              ))}
            </select>
          </div>

          <span className="text-xs text-muted font-mono">{t('research.backend', { backend: control.backend })}</span>
        </div>
      )}

      <p className="text-xs text-muted" style={{ marginTop: 12 }}>
        {t('research.note')}
      </p>
    </div>
  );
}
