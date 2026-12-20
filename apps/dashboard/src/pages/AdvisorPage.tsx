// Advisor: ask the platform advisor (advisor-agent, through the gateway).
// It answers from the platform's own docs and code and reads live paper status;
// it cannot act. Each answer shows its sources, the route it took and what it cost.
import { useState, type FormEvent } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { SectionHeader } from '@/components/ui';
import { advisorApi } from '@/api/advisor';
import type { AdvisorResponse } from '@/types/advisor';

interface Turn {
  readonly id: number;
  readonly question: string;
  readonly result: AdvisorResponse | null;
  readonly failure: string | null;
}

const EXAMPLES = ['example1', 'example2', 'example3'] as const;
const ROUTES = new Set(['corpus', 'live_status', 'out_of_scope']);

type Send = { readonly text: string; readonly threadId: string | null; readonly pending: boolean };

function send({ text, threadId, pending }: Send): Promise<AdvisorResponse> {
  return pending && threadId
    ? advisorApi.reply({ thread_id: threadId, text })
    : advisorApi.ask({ question: text, thread_id: threadId });
}

export function AdvisorPage() {
  const { t } = useTranslation('advisor');
  const [turns, setTurns] = useState<readonly Turn[]>([]);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const last = turns.at(-1);
  const pending = last?.result?.clarification != null;

  const mutation = useMutation({
    mutationFn: send,
    onSuccess: (result) => {
      setThreadId(result.thread_id);
      setTurns((prev) => prev.map((turn, i) => (i === prev.length - 1 ? { ...turn, result } : turn)));
    },
    onError: (error: Error) => {
      setTurns((prev) => prev.map((turn, i) => (i === prev.length - 1 ? { ...turn, failure: error.message } : turn)));
    },
  });

  function submit(text: string) {
    const trimmed = text.trim();
    if (!trimmed || mutation.isPending) return;
    setTurns((prev) => [...prev, { id: prev.length, question: trimmed, result: null, failure: null }]);
    setDraft('');
    mutation.mutate({ text: trimmed, threadId, pending });
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    submit(draft);
  }

  function reset() {
    setTurns([]);
    setThreadId(null);
    setDraft('');
    mutation.reset();
  }

  return (
    <div className="page-grid advisor-page">
      <SectionHeader
        title={t('title')}
        subtitle={t('subtitle')}
        actions={
          <button type="button" className="advisor-btn" onClick={reset} disabled={turns.length === 0}>
            {t('newConversation')}
          </button>
        }
      />

      <section className="card advisor-thread" aria-live="polite">
        {turns.length === 0 ? (
          <p className="text-sm text-muted">{t('empty')}</p>
        ) : (
          turns.map((turn) => <TurnView key={turn.id} turn={turn} />)
        )}
        {mutation.isPending && <p className="advisor-thinking text-sm text-muted">{t('thinking')}</p>}
      </section>

      <form className="card advisor-form" onSubmit={onSubmit}>
        <label className="text-xs text-secondary" htmlFor="advisor-input">
          {pending ? t('replyLabel') : t('question')}
        </label>
        <textarea
          id="advisor-input"
          className="advisor-form__input"
          rows={3}
          maxLength={2000}
          value={draft}
          placeholder={pending ? t('replyPlaceholder') : t('placeholder')}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault();
              submit(draft);
            }
          }}
        />
        <div className="advisor-form__actions">
          <button type="submit" className="advisor-btn advisor-btn--primary" disabled={mutation.isPending || !draft.trim()}>
            {pending ? t('reply') : t('ask')}
          </button>
          {turns.length === 0 && (
            <div className="advisor-examples">
              <span className="text-xs text-muted">{t('examples')}</span>
              {EXAMPLES.map((key) => (
                <button key={key} type="button" className="advisor-example" onClick={() => submit(t(key))}>
                  {t(key)}
                </button>
              ))}
            </div>
          )}
        </div>
      </form>
    </div>
  );
}

function TurnView({ turn }: { readonly turn: Turn }) {
  const { t } = useTranslation('advisor');
  const { result, failure } = turn;
  return (
    <article className="advisor-turn">
      <div className="advisor-turn__question">
        <span className="advisor-turn__who text-xs text-muted">{t('you')}</span>
        <p className="text-sm">{turn.question}</p>
      </div>
      {failure != null && <p className="admin-error text-sm">{t('requestFailed', { error: failure })}</p>}
      {result != null && <AnswerView result={result} />}
    </article>
  );
}

function AnswerView({ result }: { readonly result: AdvisorResponse }) {
  const { t, i18n } = useTranslation('advisor');
  if (result.clarification != null) {
    return (
      <div className="advisor-turn__answer advisor-turn__answer--clarify">
        <span className="advisor-turn__who text-xs text-muted">{t('clarify')}</span>
        <p className="text-sm">{result.clarification}</p>
      </div>
    );
  }
  const usage = result.usage;
  const locale = i18n.language === 'tr' ? 'tr-TR' : 'en-US';
  const route = result.route && ROUTES.has(result.route) ? result.route : null;
  return (
    <div className="advisor-turn__answer">
      <div className="advisor-turn__meta">
        <span className="advisor-turn__who text-xs text-muted">{t('advisor')}</span>
        {route != null && (
          <span className="badge badge-blue">{t(`route.${route as 'corpus' | 'live_status' | 'out_of_scope'}`)}</span>
        )}
        {result.refused && <span className="badge badge-yellow">{t('declined')}</span>}
        {result.tool != null && <span className="badge badge-purple">{t('tool', { name: result.tool })}</span>}
      </div>
      {result.error != null ? (
        <p className="admin-error text-sm">{t('failed', { error: result.error })}</p>
      ) : (
        <p className="advisor-answer text-sm">{result.answer ?? t('noAnswer')}</p>
      )}
      {result.citations.length > 0 && (
        <div className="advisor-sources">
          <span className="text-xs text-muted">{t('sources')}</span>
          <ul>
            {result.citations.map((id) => (
              <li key={id} className="font-mono text-xs">
                {id}
              </li>
            ))}
          </ul>
        </div>
      )}
      <p className="advisor-footer font-mono text-xs text-muted">
        {usage != null &&
          t('usage', {
            calls: usage.calls.length,
            tokens: (usage.input_tokens + usage.output_tokens).toLocaleString(locale),
            seconds: usage.seconds.toLocaleString(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 }),
          })}
        {usage != null && usage.cost_usd > 0 && t('cost', { cost: usage.cost_usd.toFixed(4) })}
        {result.trajectory.length > 0 && <span title={t('steps')}> · {result.trajectory.join(' → ')}</span>}
        {result.trace_id != null && <span> · {t('trace', { id: result.trace_id.slice(0, 12) })}</span>}
        <span> · {t('prompts', { id: result.prompts.slice(0, 8) })}</span>
      </p>
    </div>
  );
}
