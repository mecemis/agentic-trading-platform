// Kept apart from news.ts: tests replace '@/api/news' whole, and the panel
// still needs this class to tell "news is off" from "news is failing".

/** The research service runs with news collection switched off. */
export class NewsDisabledError extends Error {
  constructor() {
    super('news collection is off');
    this.name = 'NewsDisabledError';
  }
}

/** What the research service answers while news collection is off. */
export const NEWS_DISABLED_DETAIL = 'news feature not initialized';

/** React Query's own default: three retries. */
const DEFAULT_RETRIES = 3;

type RetryOption = boolean | number | ((failureCount: number, error: Error) => boolean) | undefined;

/**
 * The client's retry rule, except that a switched-off news feature is never
 * retried: it will not come back on its own.
 */
export function newsRetry(fallback: RetryOption): (failureCount: number, error: Error) => boolean {
  return (failureCount, error) => {
    if (error instanceof NewsDisabledError) return false;
    if (typeof fallback === 'function') return fallback(failureCount, error);
    if (typeof fallback === 'number') return failureCount < fallback;
    if (typeof fallback === 'boolean') return fallback;
    return failureCount < DEFAULT_RETRIES;
  };
}
