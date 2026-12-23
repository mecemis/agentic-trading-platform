import { useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import type { NewStrategyInput, StrategyParameterSpec, StrategyTemplate } from '@/api/client';
import { useCreateStrategy, useStrategyTemplates } from '@/hooks/useStrategies';

const DEFAULT_ALLOCATION_PCT = 10;
const DEFAULT_SYMBOL = 'BTC-USDT';

export interface CreatedStrategy {
  readonly strategyId: string;
  readonly symbol: string;
  readonly interval: string;
}

interface Draft {
  readonly family: string;
  readonly strategyId: string;
  readonly idEdited: boolean;
  readonly name: string;
  readonly symbol: string;
  readonly interval: string;
  readonly allocation: string;
  /** Raw input text per parameter, so a half-typed number is not lost. */
  readonly values: Readonly<Record<string, string>>;
}

type Tr = TFunction<'strategy'>;

function suggestedId(family: string): string {
  return `my-${family.replaceAll('_', '-')}-v1`;
}

function draftFor(template: StrategyTemplate, previous?: Draft): Draft {
  const keepId = previous?.idEdited ?? false;
  return {
    family: template.family,
    strategyId: keepId && previous ? previous.strategyId : suggestedId(template.family),
    idEdited: keepId,
    name: previous?.name ?? '',
    symbol: previous?.symbol ?? DEFAULT_SYMBOL,
    interval: template.default_interval,
    allocation: previous?.allocation ?? String(DEFAULT_ALLOCATION_PCT),
    values: Object.fromEntries(template.parameters.map((p) => [p.name, String(p.default)])),
  };
}

function parameterProblem(spec: StrategyParameterSpec, raw: string, t: Tr): string | null {
  const value = Number(raw);
  if (raw.trim() === '' || Number.isNaN(value)) return t('create.errNumber', { name: spec.name });
  if (spec.integer && !Number.isInteger(value)) return t('create.errInteger', { name: spec.name });
  if (value < spec.min || value > spec.max)
    return t('create.errRange', { name: spec.name, min: spec.min, max: spec.max });
  return null;
}

function toInput(draft: Draft, template: StrategyTemplate): NewStrategyInput {
  return {
    strategy_id: draft.strategyId.trim(),
    name: draft.name.trim(),
    family: draft.family,
    parameters: Object.fromEntries(template.parameters.map((p) => [p.name, Number(draft.values[p.name])])),
    symbol: draft.symbol.trim().toUpperCase(),
    interval: draft.interval,
    max_allocation_pct: Number(draft.allocation),
  };
}

function Field({ label, children }: { readonly label: string; readonly children: ReactNode }) {
  return (
    <label className="backtest-field">
      <span>{label}</span>
      {children}
    </label>
  );
}

/**
 * Create a strategy from a family template. It lands at "proposed"; from
 * there it is backtested and promoted through the gates. The gateway checks
 * every value again, so the checks here only spare a round trip.
 */
export function NewStrategyForm({ onCreated }: { readonly onCreated: (created: CreatedStrategy) => void }) {
  const { t } = useTranslation('strategy');
  const templatesQuery = useStrategyTemplates();
  const create = useCreateStrategy();
  const [draft, setDraft] = useState<Draft | null>(null);

  // A described family (rules) is drafted from words in DescribeStrategy, not filled in here.
  const templates = (templatesQuery.data?.templates ?? []).filter((tpl) => !tpl.described);
  const current = draft ?? (templates[0] ? draftFor(templates[0]) : null);
  const template = templates.find((tpl) => tpl.family === current?.family);

  if (templatesQuery.isPending) return <p className="text-sm text-muted">{t('create.loading')}</p>;
  if (templatesQuery.isError || !current || !template) {
    return (
      <p className="text-sm" style={{ color: 'var(--color-red)' }}>
        {templatesQuery.error?.message ?? t('create.noTemplates')}
      </p>
    );
  }

  const maxAllocation = templatesQuery.data?.max_allocation_pct ?? DEFAULT_ALLOCATION_PCT;
  const update = (patch: Partial<Draft>) => setDraft({ ...current, ...patch });
  const problems = template.parameters
    .map((spec) => parameterProblem(spec, current.values[spec.name] ?? '', t))
    .filter((p): p is string => p !== null);
  const allocation = Number(current.allocation);
  if (!(allocation > 0 && allocation <= maxAllocation))
    problems.push(t('create.errAllocation', { max: maxAllocation }));
  const canSubmit =
    problems.length === 0 && current.name.trim() !== '' && current.strategyId.trim() !== '' && !create.isPending;

  const handleFamily = (family: string) => {
    const next = templates.find((tpl) => tpl.family === family);
    if (next) setDraft(draftFor(next, current));
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const input = toInput(current, template);
    create.mutate(input, {
      onSuccess: () => onCreated({ strategyId: input.strategy_id, symbol: input.symbol, interval: input.interval }),
    });
  };

  return (
    <form className="backtest-form" onSubmit={handleSubmit} aria-label={t('create.title')}>
      <h3>{t('create.title')}</h3>
      <p className="text-xs text-muted">{t('create.intro')}</p>

      <div className="backtest-form__grid">
        <Field label={t('create.family')}>
          <select value={current.family} onChange={(e) => handleFamily(e.target.value)}>
            {templates.map((tpl) => (
              <option key={tpl.family} value={tpl.family}>
                {tpl.label}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t('create.strategyId')}>
          <input
            value={current.strategyId}
            onChange={(e) => update({ strategyId: e.target.value, idEdited: true })}
            pattern="[a-z][a-z0-9\-]{2,63}"
          />
        </Field>
        <Field label={t('create.name')}>
          <input value={current.name} maxLength={120} onChange={(e) => update({ name: e.target.value })} />
        </Field>
        <Field label={t('create.symbol')}>
          <input value={current.symbol} onChange={(e) => update({ symbol: e.target.value })} />
        </Field>
        <Field label={t('create.interval')}>
          <select value={current.interval} onChange={(e) => update({ interval: e.target.value })}>
            {(templatesQuery.data?.intervals ?? []).map((i) => (
              <option key={i}>{i}</option>
            ))}
          </select>
        </Field>
        <Field label={t('create.allocation')}>
          <input
            type="number"
            min={0}
            max={maxAllocation}
            step={1}
            value={current.allocation}
            onChange={(e) => update({ allocation: e.target.value })}
          />
        </Field>
      </div>

      <p className="text-xs text-secondary new-strategy__about">{template.description}</p>

      <div className="backtest-form__grid">
        {template.parameters.map((spec) => (
          <label key={spec.name} className="backtest-field" title={spec.description}>
            <span>
              <span className="font-mono">{spec.name}</span> · {spec.min}–{spec.max}
            </span>
            <input
              type="number"
              aria-label={spec.name}
              min={spec.min}
              max={spec.max}
              step={spec.step}
              value={current.values[spec.name] ?? ''}
              onChange={(e) => update({ values: { ...current.values, [spec.name]: e.target.value } })}
            />
            <span className="new-strategy__hint">{spec.description}</span>
          </label>
        ))}
      </div>

      {problems.length > 0 && (
        <ul className="new-strategy__problems text-xs">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      {create.isError && (
        <p className="text-xs new-strategy__problems" role="alert">
          {create.error.message}
        </p>
      )}

      <div className="backtest-form__actions">
        <button type="submit" className="backtest-run" disabled={!canSubmit}>
          {create.isPending ? t('create.creating') : t('create.submit')}
        </button>
        <span className="text-muted">{t('create.stageNote')}</span>
      </div>
    </form>
  );
}
