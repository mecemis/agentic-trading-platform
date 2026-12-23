import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { StrategyDraftResult } from '@/api/client';
import { useCreateStrategy } from '@/hooks/useStrategies';
import type { CreatedStrategy } from './NewStrategyForm';

const DEFAULT_ALLOCATION_PCT = 10;
const ID_STEM_MAX = 58;
const DRAFTED_BY_MAX = 100;

/** A strategy id from the model's name, in the shape the create route accepts. */
export function suggestedDraftId(name: string): string {
  const stem = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, ID_STEM_MAX);
  const lettered = /^[a-z]/.test(stem) ? stem : `my-${stem}`;
  return `${lettered.replace(/-+$/, '')}-v1`;
}

/** ``<backend>/<model>`` in the characters the gateway's ``drafted_by`` accepts. */
export function draftedBy(backend: string, model: string): string {
  return `${backend}/${model}`
    .toLowerCase()
    .replace(/[^a-z0-9._:/-]+/g, '-')
    .slice(0, DRAFTED_BY_MAX);
}

interface DraftCardProps {
  readonly result: StrategyDraftResult;
  /** The user's description, stored as the strategy's description. */
  readonly text: string;
  readonly onCreated: (created: CreatedStrategy) => void;
  readonly onDiscard: () => void;
}

function NoteList({ title, items }: { readonly title: string; readonly items: readonly string[] }) {
  if (items.length === 0) return null;
  return (
    <div>
      <span className="text-xs font-semibold text-secondary">{title}</span>
      <ul className="text-sm">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}

/** A model's draft for review: only Add strategy creates anything. */
export function DraftCard({ result, text, onCreated, onDiscard }: DraftCardProps) {
  const { t } = useTranslation('strategy');
  const create = useCreateStrategy();
  const draft = result.draft;
  const [strategyId, setStrategyId] = useState(() => suggestedDraftId(draft?.name ?? ''));
  const [allocation, setAllocation] = useState(String(DEFAULT_ALLOCATION_PCT));
  const model = `${result.backend}/${result.model}`;

  if (!result.ok || draft === null) {
    return (
      <div className="card new-strategy">
        <div className="new-strategy__problems" role="alert">
          <p className="text-sm">{t('describe.failed')}</p>
          <ul className="text-xs">
            {result.problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        </div>
        <button type="button" className="tabs__tab" onClick={onDiscard}>
          {t('describe.discard')}
        </button>
      </div>
    );
  }

  const add = () =>
    create.mutate(
      {
        strategy_id: strategyId.trim(),
        name: draft.name,
        family: 'rules',
        parameters: draft.parameters,
        description: text,
        drafted_by: draftedBy(result.backend, result.model),
        symbol: draft.symbol,
        interval: draft.interval,
        max_allocation_pct: Number(allocation),
      },
      { onSuccess: () => onCreated({ strategyId: strategyId.trim(), symbol: draft.symbol, interval: draft.interval }) },
    );

  return (
    <div className="card new-strategy">
      <span className="text-sm font-semibold">
        {draft.name} · {draft.symbol} · {draft.interval}
      </span>
      <p className="text-xs text-muted">{t('describe.draftedBy', { model })}</p>
      <NoteList title={t('describe.rules')} items={result.lines} />
      <NoteList title={t('describe.assumptions')} items={result.assumptions} />
      {result.unsupported.length > 0 && (
        <div className="new-strategy__problems" role="alert">
          <NoteList title={t('describe.unsupported')} items={result.unsupported} />
        </div>
      )}
      <div className="backtest-form">
        <label className="backtest-field">
          <span>{t('create.strategyId')}</span>
          <input value={strategyId} onChange={(e) => setStrategyId(e.target.value)} />
        </label>
        <label className="backtest-field">
          <span>{t('create.allocation')}</span>
          <input type="number" min={1} value={allocation} onChange={(e) => setAllocation(e.target.value)} />
        </label>
      </div>
      {create.isError && (
        <p className="text-xs new-strategy__problems" role="alert">
          {create.error.message}
        </p>
      )}
      <div className="flex gap-2">
        <button type="button" className="backtest-run" onClick={add} disabled={create.isPending}>
          {t('describe.add')}
        </button>
        <button type="button" className="tabs__tab" onClick={onDiscard} disabled={create.isPending}>
          {t('describe.discard')}
        </button>
      </div>
    </div>
  );
}
