import { describe, expect, test } from 'vitest';
import { aiLevelsToLines, aiZonesToSpecs, biasBadge, levelsToLines, pivotsToLines, zonesToSpecs } from './levels';
import type { LevelsResponse, PivotsDto } from '@/types/market';
import type { MarketPairAnalysis } from '@/types/marketAnalysis';

const PIVOTS: PivotsDto = {
  period: 'day',
  period_start_t: 0,
  pp: 100,
  r1: 110,
  r2: 120,
  r3: 130,
  s1: 90,
  s2: 80,
  s3: 70,
};

function response(overrides: Partial<LevelsResponse> = {}): LevelsResponse {
  return {
    symbol: 'BTC-USDT',
    exchange: 'binance',
    interval: '1h',
    lookback: 500,
    candle_count: 500,
    computed_at: '2026-07-10T00:00:00Z',
    last_close: 100,
    atr: 2,
    levels: [],
    zones: [],
    pivots: null,
    bias: { direction: 'neutral', score: 0, notes: [] },
    ...overrides,
  };
}

describe('levelsToLines', () => {
  test('maps kind and encodes touch count in the label', () => {
    const lines = levelsToLines([
      { price: 95, kind: 'support', strength: 4, touches: 3, first_touch_t: 0, last_touch_t: 10 },
      { price: 105, kind: 'resistance', strength: 2, touches: 2, first_touch_t: 0, last_touch_t: 10 },
    ]);

    expect(lines).toEqual([
      { price: 95, kind: 'support', source: 'computed', label: 'S ×3' },
      { price: 105, kind: 'resistance', source: 'computed', label: 'R ×2' },
    ]);
  });
});

describe('pivotsToLines', () => {
  test('returns empty for null pivots', () => {
    expect(pivotsToLines(null)).toEqual([]);
  });

  test('emits all seven floor pivots tagged with the period', () => {
    const lines = pivotsToLines(PIVOTS);

    expect(lines).toHaveLength(7);
    expect(lines.every((l) => l.kind === 'pivot' && l.source === 'computed')).toBe(true);
    expect(lines.map((l) => l.label)).toEqual([
      'R3 (day)',
      'R2 (day)',
      'R1 (day)',
      'PP (day)',
      'S1 (day)',
      'S2 (day)',
      'S3 (day)',
    ]);
    expect(lines.map((l) => l.price)).toEqual([130, 120, 110, 100, 90, 80, 70]);
  });
});

describe('zonesToSpecs', () => {
  test('keeps band bounds and kind, tagging the computed source', () => {
    const specs = zonesToSpecs([
      { kind: 'accumulation', low: 94, high: 96, level_price: 95 },
      { kind: 'distribution', low: 104, high: 106, level_price: 105 },
    ]);

    expect(specs).toEqual([
      { low: 94, high: 96, kind: 'accumulation', source: 'computed' },
      { low: 104, high: 106, kind: 'distribution', source: 'computed' },
    ]);
  });
});

const AI_ANALYSIS: MarketPairAnalysis = {
  summary: 'Consolidating under resistance.',
  direction: 'bullish',
  confidence: 0.6,
  horizon: 'days',
  technical_read: 'Holding above EMA50.',
  news_read: '',
  key_supports: [{ price: 62394, importance: 'major', rationale: 'demand cluster' }],
  key_resistances: [{ price: 64312, importance: 'moderate', rationale: 'supply' }],
  zones: [{ kind: 'accumulation', low: 62300, high: 62700, rationale: 'prior demand' }],
  catalysts: [],
  risks: ['rejection'],
  invalidation: '1d close below 61.9k',
  disclaimer: 'research only',
};

describe('aiLevelsToLines / aiZonesToSpecs', () => {
  test('maps AI supports/resistances to violet ai-source lines', () => {
    const lines = aiLevelsToLines(AI_ANALYSIS);

    expect(lines).toEqual([
      { price: 62394, kind: 'support', source: 'ai', label: 'AI S (major)' },
      { price: 64312, kind: 'resistance', source: 'ai', label: 'AI R (moderate)' },
    ]);
  });

  test('maps AI zones to ai-source band specs', () => {
    expect(aiZonesToSpecs(AI_ANALYSIS)).toEqual([
      { low: 62300, high: 62700, kind: 'accumulation', source: 'ai' },
    ]);
  });
});

describe('biasBadge', () => {
  test('renders arrow, signed score and joined notes', () => {
    const badge = biasBadge(
      response({ bias: { direction: 'up', score: 0.7, notes: ['EMA up', 'RSI 61'] } }),
    );

    expect(badge.arrow).toBe('▲');
    expect(badge.text).toBe('bias up (+0.70)');
    expect(badge.tone).toBe('up');
    expect(badge.tooltip).toBe('EMA up\nRSI 61');
  });

  test('down bias gets a negative sign and down tone', () => {
    const badge = biasBadge(response({ bias: { direction: 'down', score: -0.45, notes: [] } }));

    expect(badge.arrow).toBe('▼');
    expect(badge.text).toBe('bias down (-0.45)');
    expect(badge.tone).toBe('down');
  });
});
