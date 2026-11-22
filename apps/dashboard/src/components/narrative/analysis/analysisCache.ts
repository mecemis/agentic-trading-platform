// Persistent, manual-only cache for narrative AI analyses.
//
// Analyses are expensive LLM calls, so a result is kept **until the operator
// re-runs it** (or clears the cache in Settings) — no time expiry. The React
// Query cache is in-memory (lost on reload), so we mirror each result to
// localStorage and seed the query from it on mount. That makes a run survive
// page reloads, matching "keep it until I trigger it again".

const CACHE_PREFIX = 'nrv-ai-cache:';

/** React Query key prefix shared by every analysis query (NOT the backends query). */
export const ANALYSIS_QUERY_ROOT = 'narrative-analysis';

interface CacheEntry<T> {
  readonly data: T;
  readonly at: number; // ms epoch when the analysis was produced
}

function storageKey(queryKey: ReadonlyArray<unknown>): string {
  return CACHE_PREFIX + JSON.stringify(queryKey);
}

export function readAnalysisCache<T>(queryKey: ReadonlyArray<unknown>): CacheEntry<T> | undefined {
  try {
    const raw = localStorage.getItem(storageKey(queryKey));
    return raw == null ? undefined : (JSON.parse(raw) as CacheEntry<T>);
  } catch {
    return undefined; // unavailable / corrupt entry — fall back to a fresh run
  }
}

export function writeAnalysisCache<T>(queryKey: ReadonlyArray<unknown>, data: T): void {
  try {
    localStorage.setItem(storageKey(queryKey), JSON.stringify({ data, at: Date.now() } satisfies CacheEntry<T>));
  } catch {
    // quota / serialization failure is non-fatal — the in-memory cache still holds it
  }
}

/**
 * Newest cached entry whose query key *starts with* `keyPrefix` (e.g. the
 * latest pair analysis for a symbol across intervals/backends). Used to
 * restore chart overlays after a reload without knowing the full key.
 */
export function readLatestAnalysisCache<T>(keyPrefix: ReadonlyArray<unknown>): CacheEntry<T> | undefined {
  // '["market-analysis","BTC-USDT"]' → '["market-analysis","BTC-USDT"' so both
  // the exact key and longer keys (more segments appended) prefix-match.
  const prefix = CACHE_PREFIX + JSON.stringify(keyPrefix).slice(0, -1);
  let best: CacheEntry<T> | undefined;
  for (const key of analysisCacheKeys()) {
    if (!key.startsWith(prefix)) continue;
    try {
      const raw = localStorage.getItem(key);
      if (raw == null) continue;
      const entry = JSON.parse(raw) as CacheEntry<T>;
      if (best === undefined || entry.at > best.at) best = entry;
    } catch {
      // corrupt entry — skip it
    }
  }
  return best;
}

function analysisCacheKeys(): string[] {
  const keys: string[] = [];
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k != null && k.startsWith(CACHE_PREFIX)) keys.push(k);
    }
  } catch {
    // localStorage unavailable
  }
  return keys;
}

/** How many analyses are currently cached in this browser. */
export function countAnalysisCache(): number {
  return analysisCacheKeys().length;
}

/** Drop every cached analysis from localStorage. Returns how many were removed. */
export function clearAnalysisCache(): number {
  const keys = analysisCacheKeys();
  for (const k of keys) localStorage.removeItem(k);
  return keys.length;
}
