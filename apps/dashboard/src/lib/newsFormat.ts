// Formatting helpers for the news panel + chart overlay.

import i18n from '@/i18n';
import { floorBucketSec } from '@/lib/candles';
import type { ChartInterval, SignalMarkerSpec } from '@/types/market';
import type { AnalysisDirection, NewsArticleListItem, NewsRelevance } from '@/types/news';

/** Locale-aware direction label (catalog `common:direction.*`).
 * Prefer this over the static DIRECTION_LABELS map in migrated surfaces. */
export function directionLabel(direction: AnalysisDirection): string {
  return i18n.t(`direction.${direction}`);
}

const HORIZON_KEYS = new Set([
  'intraday',
  'days',
  'weeks',
  'immediate',
  'days_1_3',
  'weeks_1_2',
  'longer_term',
] as const);
type HorizonKey = typeof HORIZON_KEYS extends Set<infer K> ? K : never;

/** Locale-aware analysis/impact-horizon label; unknown values render as-is. */
export function horizonLabel(horizon: string): string {
  return HORIZON_KEYS.has(horizon as HorizonKey) ? i18n.t(`horizon.${horizon as HorizonKey}`) : horizon;
}

/** Locale-aware relevance label (catalog `common:relevance.*`). */
export function relevanceLabel(relevance: NewsRelevance): string {
  return i18n.t(`relevance.${relevance}`);
}

/** Locale-aware body-extraction note; empty string when there is nothing to say. */
export function contentStatusNote(status: string): string {
  const known = ['pending', 'skipped_robots', 'skipped_paywall', 'failed', 'too_large', 'unsupported'] as const;
  const match = known.find((k) => k === status);
  return match !== undefined ? i18n.t(`news:contentStatus.${match}`) : '';
}

/** Compact age like '38m', '5h', '3d'; day-precision items show the date. */
export function formatArticleAge(publishedAt: string, precision: 'minute' | 'day' | 'unknown'): string {
  const ms = Date.parse(publishedAt);
  if (Number.isNaN(ms)) return '—';
  if (precision === 'day') {
    return new Date(ms).toISOString().slice(0, 10);
  }
  const ageMin = Math.max(0, Math.floor((Date.now() - ms) / 60_000));
  if (ageMin < 60) return `${ageMin}m`;
  if (ageMin < 48 * 60) return `${Math.floor(ageMin / 60)}h`;
  return `${Math.floor(ageMin / (24 * 60))}d`;
}

export const RELEVANCE_LABELS: Record<NewsRelevance, string> = {
  direct: 'direct',
  indirect: 'ecosystem',
  broad_market: 'broad market',
};

/** StatusBadge palette status per relevance level. */
export const RELEVANCE_BADGE: Record<NewsRelevance, string> = {
  direct: 'approved', // green
  indirect: 'proposed', // blue
  broad_market: 'muted', // gray
};

export const DIRECTION_LABELS: Record<AnalysisDirection, string> = {
  strongly_bullish: 'strongly bullish',
  bullish: 'bullish',
  neutral: 'neutral',
  bearish: 'bearish',
  strongly_bearish: 'strongly bearish',
  uncertain: 'uncertain',
};

export const DIRECTION_BADGE: Record<AnalysisDirection, string> = {
  strongly_bullish: 'approved',
  bullish: 'approved',
  neutral: 'muted',
  bearish: 'critical',
  strongly_bearish: 'critical',
  uncertain: 'warning',
};

/**
 * Chart overlay: one purple marker per direct/indirect article at its
 * published-at bucket. Broad-market and day-precision items are skipped —
 * a marker at midnight for "sometime that day" is noise, not signal.
 */
export function newsToMarkers(
  articles: readonly NewsArticleListItem[],
  interval: ChartInterval,
): SignalMarkerSpec[] {
  return articles
    .filter(
      (a) =>
        a.published_at_precision === 'minute' &&
        (a.relevance === 'direct' || a.relevance === 'indirect'),
    )
    .flatMap((a) => {
      const ms = Date.parse(a.published_at);
      if (Number.isNaN(ms)) return [];
      return [
        {
          t: floorBucketSec(Math.floor(ms / 1000), interval),
          kind: 'news' as const,
          order_id: a.article_id,
        },
      ];
    })
    .sort((a, b) => a.t - b.t);
}

export const CONTENT_STATUS_NOTES: Record<string, string> = {
  pending: 'Body extraction pending — headline only for now.',
  extracted: '',
  skipped_robots: 'Publisher disallows automated access (robots.txt) — headline only.',
  skipped_paywall: 'Article is paywalled — headline only.',
  failed: 'Body extraction failed — headline only.',
  too_large: 'Article page exceeded the size cap — headline only.',
  unsupported: 'Unsupported content type — headline only.',
};
