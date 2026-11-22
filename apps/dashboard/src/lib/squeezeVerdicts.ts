// Per-symbol AI verdicts, so the ranked table can show what the operator's own
// analyses concluded without re-running them.
//
// Separate from `analysisCache` on purpose. That cache stores whole analyses
// keyed by the query that produced them and keeps them until the operator
// re-runs — right for a modal the operator opened deliberately. A verdict shown
// as a COLUMN is read passively beside a live tape, so it expires: a two-day-old
// judged probability sitting next to today's price is not stale data, it is a
// wrong number. Entries older than MAX_AGE_MS are dropped on read.

import type { SqueezeAssessment } from '@/types/squeezeAnalysis';

const PREFIX = 'squeeze-ai-verdict:';
//: One day. The tape underneath the column moves hourly; beyond a day the two
//: are describing different markets.
const MAX_AGE_MS = 24 * 60 * 60 * 1000;

export interface SqueezeVerdict extends SqueezeAssessment {
  /** ms epoch the analysis was produced — drives both expiry and the age hint. */
  readonly at: number;
}

type VerdictMap = Record<string, SqueezeVerdict>;

function storageKey(market: string, direction: string): string {
  return `${PREFIX}${market}:${direction}`;
}

export function readVerdicts(market: string, direction: string, now = Date.now()): VerdictMap {
  let parsed: VerdictMap;
  try {
    const raw = localStorage.getItem(storageKey(market, direction));
    if (raw == null) return {};
    parsed = JSON.parse(raw) as VerdictMap;
  } catch {
    return {}; // unavailable / corrupt — an empty column beats a wrong one
  }
  const fresh: VerdictMap = {};
  for (const [symbol, verdict] of Object.entries(parsed)) {
    if (verdict && now - verdict.at <= MAX_AGE_MS) fresh[symbol] = verdict;
  }
  return fresh;
}

/** Merge new verdicts over the stored ones and persist. Returns the merged map. */
export function writeVerdicts(
  market: string,
  direction: string,
  incoming: Record<string, SqueezeAssessment>,
  now = Date.now(),
): VerdictMap {
  const merged = readVerdicts(market, direction, now);
  for (const [symbol, assessment] of Object.entries(incoming)) {
    merged[symbol] = { ...assessment, at: now };
  }
  try {
    localStorage.setItem(storageKey(market, direction), JSON.stringify(merged));
  } catch {
    // quota failure is non-fatal — the caller still holds the merged map
  }
  return merged;
}
