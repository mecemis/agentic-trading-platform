import { useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { createPortal } from 'react-dom';
import { useQuery } from '@tanstack/react-query';
import type { AnalysisBackends } from '@/types/narrative';
import { LoadingSpinner } from '@/components/ui';
import { formatAiBackend } from '@/lib/aiBackend';
import { AiPickSelects, resolvePick, type AiPick } from './AiPickSelects';
import { fmtDate, fmtTime } from '@/lib/format';
import { readAnalysisCache, writeAnalysisCache } from './analysisCache';

// A result is cached **permanently** — no time expiry. It is kept until the
// operator clicks "Re-run", switches backend (a different query key), or clears
// the cache in Settings. The React Query cache is in-memory (lost on reload), so
// we also mirror each result to localStorage and seed the query from it on mount,
// making a run survive reloads. Never auto-runs on open.

/** The minimal response shape every narrative analysis shares. */
export interface AnalysisMetaResponse {
  readonly backend: string;
  readonly model: string;
  readonly snapshot_generated_at: string;
  readonly analysis: { readonly disclaimer: string };
}

interface Props<T extends AnalysisMetaResponse> {
  readonly title: string;
  readonly queryKey: ReadonlyArray<unknown>;
  /** Runs the analysis on the window's pick (both undefined = the job decides). */
  readonly queryFn: (pick: AiPick) => Promise<T>;
  readonly backends: AnalysisBackends | undefined;
  readonly backend: string | undefined;
  readonly onBackendChange: (backend: string) => void;
  readonly onClose: () => void;
  readonly renderBody: (data: T) => ReactNode;
  /**
   * Called whenever a result becomes available — a fresh run OR a cached one
   * restored on mount. Lets a caller lift conclusions out of the modal (the
   * squeeze table's AI column) without duplicating the query or reaching into
   * the cache behind the shell's back.
   */
  readonly onData?: (data: T) => void;
}

/**
 * Portaled, cached, manually-triggered shell for every on-demand narrative
 * analysis. Owns the run/cache/backend UX; callers supply the fetch + body.
 */
export function AnalysisModalShell<T extends AnalysisMetaResponse>({
  title,
  queryKey,
  queryFn,
  backends,
  backend,
  onBackendChange,
  onClose,
  renderBody,
  onData,
}: Props<T>) {
  const { t } = useTranslation();
  // A model name belongs to one source, so the pick remembers which: switching
  // the source drops the model instead of asking the new one for it.
  const [picked, setPicked] = useState<AiPick>({ backend: undefined, model: undefined });
  const model = picked.backend === backend ? picked.model : undefined;
  const pick = resolvePick(backends, backend, model);
  // The pick is part of the key: a result produced by one model must not be
  // served as another's when the operator switches.
  const fullKey = [...queryKey, pick.backend ?? null, pick.model ?? null];
  const query = useQuery<T, Error>({
    queryKey: fullKey,
    queryFn: async () => {
      const result = await queryFn(pick);
      writeAnalysisCache(fullKey, result); // persist so the run survives reloads
      return result;
    },
    enabled: false, // never auto-run on open — the operator triggers explicitly
    staleTime: Infinity, // permanent — only a manual Re-run refetches
    gcTime: Infinity,
    retry: false, // expensive LLM call — don't silently retry on failure
    initialData: () => readAnalysisCache<T>(fullKey)?.data,
    initialDataUpdatedAt: () => readAnalysisCache<T>(fullKey)?.at,
  });
  const run = () => {
    void query.refetch();
  };

  const data = query.data;
  const isBusy = query.isFetching;

  // Fires on the run that produced the data and again when a cached result is
  // restored, which is what the caller wants: the conclusion is available in
  // both cases and the caller de-duplicates by symbol.
  useEffect(() => {
    if (data !== undefined) onData?.(data);
  }, [data, onData]);

  const modal = (
    <div className="news-modal__overlay nrv-an__overlay" onClick={onClose} role="presentation">
      <div className="news-modal nrv-an" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <button className="news-modal__close" onClick={onClose} aria-label={t('actions.close')}>
          ✕
        </button>
        <h3 className="news-modal__title">{title}</h3>

        <div className="nrv-an__controls">
          <AiPickSelects
            backends={backends}
            backend={backend}
            onBackendChange={onBackendChange}
            model={model}
            onModelChange={(next) => setPicked({ backend, model: next })}
            disabled={isBusy}
          />
          <button className="nrv-an__rerun" onClick={run} disabled={isBusy}>
            {isBusy ? t('aiShell.analyzing') : data !== undefined ? t('actions.rerun') : t('actions.run')}
          </button>
          {data !== undefined && (
            <span className="nrv-an__modelmeta text-xs text-muted">
              {formatAiBackend(data.backend)} · {data.model} · {t('aiShell.metaData')}{' '}
              {fmtDate(data.snapshot_generated_at)} · {t('aiShell.metaRan')}{' '}
              {fmtTime(query.dataUpdatedAt)}
            </span>
          )}
        </div>

        {isBusy && (
          <div className="nrv-an__loading">
            <LoadingSpinner />
            <span className="text-xs text-muted">{t('aiShell.slowNote')}</span>
          </div>
        )}
        {query.isError && !isBusy && (
          <div className="nrv-an__error">{t('aiShell.failed', { error: String(query.error?.message ?? '') })}</div>
        )}
        {data === undefined && !isBusy && !query.isError && (
          <p className="nrv-an__idle text-sm text-muted">
            {t('aiShell.idle')}
          </p>
        )}
        {data !== undefined && !isBusy && (
          <div className="nrv-an__body">
            {renderBody(data)}
            <p className="nrv-an__disclaimer">{data.analysis.disclaimer}</p>
          </div>
        )}
      </div>
    </div>
  );

  return createPortal(modal, document.body);
}
