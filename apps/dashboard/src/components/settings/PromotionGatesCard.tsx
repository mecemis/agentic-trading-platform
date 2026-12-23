import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { GATE_KEYS, type GateKey, type GateStep, type GateValues, type PromotionGatesView } from '@/api/gates';
import { usePromotionGates, useResetPromotionGates, useSavePromotionGates } from '@/hooks/useStrategies';

const STEPS: readonly GateStep[] = ['backtested', 'approved'];

type Drafts = Readonly<Record<GateKey, string>>;

function toDrafts(values: GateValues): Drafts {
  return Object.fromEntries(GATE_KEYS.map((k) => [k, String(values[k])])) as Drafts;
}

/** The problem with one field, or null when it is a number inside its bounds. */
function fieldProblem(
  key: GateKey,
  raw: string,
  bounds: PromotionGatesView['bounds'],
  t: TFunction<'settings'>,
): string | null {
  const { min, max, integer } = bounds[key];
  const value = Number(raw);
  const name = t(`gates.field.${key}`);
  const ok = raw.trim() !== '' && Number.isFinite(value) && value >= min && value <= max;
  if (integer && !(ok && Number.isInteger(value))) return t('gates.wholeBetween', { name, min, max });
  return ok ? null : t('gates.between', { name, min, max });
}

interface StepFormProps {
  readonly step: GateStep;
  readonly view: PromotionGatesView;
  readonly saved: boolean;
  readonly onSaved: (step: GateStep | null) => void;
}

/** One step's seven gates; mounted afresh whenever the stored values change. */
function StepForm({ step, view, saved, onSaved }: StepFormProps) {
  const { t } = useTranslation('settings');
  const save = useSavePromotionGates();
  const reset = useResetPromotionGates();
  const current = view.stages[step];
  const [drafts, setDrafts] = useState<Drafts>(() => toDrafts(current.values));

  const problems = GATE_KEYS.map((k) => fieldProblem(k, drafts[k], view.bounds, t)).filter((p) => p !== null);
  const busy = save.isPending || reset.isPending;
  const error = save.error ?? reset.error;

  const submit = () => {
    const values = Object.fromEntries(GATE_KEYS.map((k) => [k, Number(drafts[k])])) as GateValues;
    onSaved(null);
    save.mutate({ stage: step, values }, { onSuccess: () => onSaved(step) });
  };

  return (
    <fieldset className="settings-card__group" aria-label={t(`gates.step.${step}`)}>
      <legend className="text-sm font-semibold">{t(`gates.step.${step}`)}</legend>
      {current.custom && <span className="text-xs text-secondary">{t('gates.custom')}</span>}
      {GATE_KEYS.map((key) => (
        <label key={key} className="backtest-field">
          <span>{t(`gates.field.${key}`)}</span>
          <input
            type="number"
            step="any"
            aria-label={t(`gates.field.${key}`)}
            value={drafts[key]}
            onChange={(e) => setDrafts({ ...drafts, [key]: e.target.value })}
          />
        </label>
      ))}
      {problems.length > 0 && (
        <ul className="text-xs new-strategy__problems">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      <div className="flex gap-2">
        <button type="button" className="backtest-run" disabled={busy || problems.length > 0} onClick={submit}>
          {t('gates.save')}
        </button>
        {current.custom && (
          <button
            type="button"
            className="tabs__tab"
            disabled={busy}
            onClick={() => reset.mutate(step, { onSuccess: () => onSaved(null) })}
          >
            {t('gates.reset')}
          </button>
        )}
      </div>
      {saved && (
        <p className="text-xs" role="status">
          {t(`gates.saved.${step}`)}
        </p>
      )}
      {error && (
        <p className="text-xs new-strategy__problems" role="alert">
          {error.message}
        </p>
      )}
    </fieldset>
  );
}

/**
 * Settings → Promotion gates: the thresholds a backtest run must meet at each
 * of the two steps to paper trading. promotion-svc checks the bounds again and
 * reads the saved values on every advance; the gateway audits each change.
 */
export function PromotionGatesCard() {
  const { t } = useTranslation('settings');
  const query = usePromotionGates();
  const [savedStep, setSavedStep] = useState<GateStep | null>(null);
  const view = query.data;

  return (
    <div className="card settings-card" data-testid="promotion-gates-card">
      <div className="settings-card__header">
        <span className="text-sm font-semibold text-secondary">{t('gates.title')}</span>
      </div>
      <p className="text-xs text-secondary">{t('gates.subtitle')}</p>
      {query.isError && (
        <p className="text-xs new-strategy__problems" role="alert">
          {query.error.message}
        </p>
      )}
      {view &&
        STEPS.map((step) => (
          <StepForm
            key={`${step}-${JSON.stringify(view.stages[step].values)}`}
            step={step}
            view={view}
            saved={savedStep === step}
            onSaved={setSavedStep}
          />
        ))}
      <p className="text-xs text-secondary">{t('gates.fixed')}</p>
    </div>
  );
}
