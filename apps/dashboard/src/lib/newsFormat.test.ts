import { describe, expect, test } from 'vitest';
import { formatArticleAge, newsToMarkers } from './newsFormat';
import type { NewsArticleListItem } from '@/types/news';

function article(overrides: Partial<NewsArticleListItem>): NewsArticleListItem {
  return {
    article_id: 'a1',
    title: 't',
    publisher: 'p',
    canonical_url: 'https://pub.example/a',
    source: 'finviz',
    source_url: '',
    published_at: '2026-07-06T10:32:00Z',
    published_at_precision: 'minute',
    content_status: 'extracted',
    ingested_at: '2026-07-06T10:40:00Z',
    relevance: 'direct',
    matched_alias: null,
    confidence: 1,
    assets: [],
    latest_analysis_id: null,
    analysis_status: null,
    ...overrides,
  };
}

describe('newsToMarkers', () => {
  test('buckets minute-precision direct articles to the chart interval', () => {
    const markers = newsToMarkers([article({})], '5m');
    expect(markers).toEqual([
      { t: Date.parse('2026-07-06T10:30:00Z') / 1000, kind: 'news', order_id: 'a1' },
    ]);
  });

  test('skips day-precision and broad-market articles', () => {
    const markers = newsToMarkers(
      [
        article({ article_id: 'day', published_at_precision: 'day' }),
        article({ article_id: 'broad', relevance: 'broad_market' }),
        article({ article_id: 'indirect', relevance: 'indirect' }),
      ],
      '5m',
    );
    expect(markers.map((m) => m.order_id)).toEqual(['indirect']);
  });

  test('sorts by time', () => {
    const markers = newsToMarkers(
      [
        article({ article_id: 'late', published_at: '2026-07-06T12:00:00Z' }),
        article({ article_id: 'early', published_at: '2026-07-06T09:00:00Z' }),
      ],
      '1h',
    );
    expect(markers.map((m) => m.order_id)).toEqual(['early', 'late']);
  });
});

describe('formatArticleAge', () => {
  test('day precision renders the date, not a fake age', () => {
    expect(formatArticleAge('2026-06-26T00:00:00Z', 'day')).toBe('2026-06-26');
  });

  test('invalid timestamp renders a dash', () => {
    expect(formatArticleAge('garbage', 'minute')).toBe('—');
  });
});
