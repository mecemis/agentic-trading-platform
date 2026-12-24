import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import type { FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '@/api/client';
import type { StrategyDraftInput } from '@/api/client';
import { currentLocale } from '@/i18n';
import { AiPickSelects, resolvePick, type AiPick } from '@/components/narrative/analysis/AiPickSelects';
import { DraftCard } from './DraftCard';
import type { CreatedStrategy } from './NewStrategyForm';

const MIN_TEXT = 10;
const MAX_TEXT = 2000;
const DEFAULT_SYMBOL = 'BTC-USDT';
/** The intervals a strategy may run on (platform_strategies.families.STRATEGY_INTERVALS). */
const INTERVALS = ['1m', '5m', '15m', '1h', '4h', '1d'] as const;

/** Describe a strategy in words; a model drafts rules for review, and nothing is stored until Add. */
export function DescribeStrategy({ onCreated }: { readonly onCreated: (created: CreatedStrategy) => void }) {
  const { t } = useTranslation('strategy');
  const [text, setText] = useState('');
  const [symbol, setSymbol] = useState(DEFAULT_SYMBOL);
  const [interval, setInterval] = useState<string>('1h');
  // Source and model start from the strategy-draft job's own pick; untouched,
  // the form sends neither and the job decides.
  const backends = useQuery({ queryKey: ['draft-backends'], queryFn: api.getDraftBackends, staleTime: 60_000 }).data;
  const [picked, setPicked] = useState<AiPick>({ backend: undefined, model: undefined });
  const draft = useMutation({ mutationFn: (body: StrategyDraftInput) => api.draftStrategy(body) });

  const trimmed = text.trim();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const pick = resolvePick(backends, picked.backend, picked.model);
    draft.mutate({
      text: trimmed,
      language: currentLocale(),
      symbol: symbol.trim().toUpperCase(),
      interval,
      ...(pick.backend !== undefined ? { backend: pick.backend } : {}),
      ...(pick.model !== undefined ? { model: pick.model } : {}),
    });
  };

  return (
    <div className="card new-strategy">
      <span className="text-sm font-semibold">{t('describe.title')}</span>
      <p className="text-xs text-muted">{t('describe.subtitle')}</p>
      <form className="backtest-form" onSubmit={submit}>
        <label className="backtest-field" style={{ flexBasis: '100%' }}>
          <span>{t('describe.text')}</span>
          <textarea
            rows={3}
            maxLength={MAX_TEXT}
            value={text}
            placeholder={t('describe.placeholder')}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        <label className="backtest-field">
          <span>{t('create.symbol')}</span>
          <input value={symbol} onChange={(e) => setSymbol(e.target.value)} />
        </label>
        <label className="backtest-field">
          <span>{t('create.interval')}</span>
          <select value={interval} onChange={(e) => setInterval(e.target.value)}>
            {INTERVALS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
        {backends !== undefined && backends.backends.length > 1 && (
          <div className="backtest-field" role="group" aria-label={t('describe.source')}>
            <span>{t('describe.source')}</span>
            <span className="describe-strategy__ai">
              <AiPickSelects
                backends={backends}
                backend={picked.backend}
                onBackendChange={(backend) => setPicked({ backend, model: undefined })}
                model={picked.model}
                onModelChange={(model) => setPicked({ ...picked, model })}
                disabled={draft.isPending}
                className="text-xs font-mono"
              />
            </span>
          </div>
        )}
        <button type="submit" className="backtest-run" disabled={trimmed.length < MIN_TEXT || draft.isPending}>
          {draft.isPending ? t('describe.drafting') : t('describe.submit')}
        </button>
      </form>
      {draft.isError && (
        <p className="text-xs new-strategy__problems" role="alert">
          {draft.error.message}
        </p>
      )}
      {draft.data && (
        <DraftCard
          key={JSON.stringify(draft.data.draft)}
          result={draft.data}
          text={trimmed}
          onCreated={(created) => {
            draft.reset();
            setText('');
            onCreated(created);
          }}
          onDiscard={() => draft.reset()}
        />
      )}
    </div>
  );
}
