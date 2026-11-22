import { describe, expect, test } from 'vitest';
import { buildProjection, fuseOutlook, scoreToDirection } from './outlook';
import type { BiasDto, CandleDto } from '@/types/market';
import type { MarketPairAnalysis } from '@/types/marketAnalysis';
import type { NewsSynthesis } from '@/types/newsSynthesis';

function technical(direction: MarketPairAnalysis['direction'], confidence: number): MarketPairAnalysis {
  return {
    summary: 's',
    direction,
    confidence,
    horizon: 'days',
    technical_read: 't',
    news_read: '',
    key_supports: [],
    key_resistances: [],
    zones: [],
    catalysts: [],
    risks: [],
    invalidation: 'i',
    disclaimer: 'd',
  };
}

function news(direction: NewsSynthesis['direction'], confidence: number): NewsSynthesis {
  return {
    summary: 's',
    direction,
    confidence,
    key_drivers: ['k'],
    risk_events: [],
    discounted: [],
    disclaimer: 'd',
  };
}

function bias(score: number): BiasDto {
  return { direction: score > 0 ? 'up' : score < 0 ? 'down' : 'neutral', score, notes: [] };
}

function candles(closes: readonly number[], stepSec = 3600): CandleDto[] {
  return closes.map((c, i) => ({ t: i * stepSec, o: c, h: c + 1, l: c - 1, c, v: 1, qv: 0, n: 0 }));
}

describe('scoreToDirection', () => {
  test('maps thresholds to the 6-level enum', () => {
    expect(scoreToDirection(0.7)).toBe('strongly_bullish');
    expect(scoreToDirection(0.3)).toBe('bullish');
    expect(scoreToDirection(0.1)).toBe('neutral');
    expect(scoreToDirection(-0.1)).toBe('neutral');
    expect(scoreToDirection(-0.3)).toBe('bearish');
    expect(scoreToDirection(-0.7)).toBe('strongly_bearish');
  });
});

describe('fuseOutlook', () => {
  test('returns null with no components', () => {
    expect(fuseOutlook({})).toBeNull();
  });

  test('all three agree — weighted blend with full weights', () => {
    const read = fuseOutlook({
      technical: technical('bullish', 1),
      news: news('bullish', 1),
      bias: bias(0.5),
    });

    // 0.4·0.5 + 0.3·0.5 + 0.3·0.5·0.5(bias conf=|0.5|) = 0.2+0.15+0.075 = 0.425
    expect(read).not.toBeNull();
    expect(read!.score).toBeCloseTo(0.425);
    expect(read!.direction).toBe('bullish');
    expect(read!.parts).toHaveLength(3);
    expect(read!.parts.map((p) => p.weight).reduce((a, b) => a + b, 0)).toBeCloseTo(1);
  });

  test('renormalizes weights over the available subset', () => {
    const read = fuseOutlook({ technical: technical('strongly_bullish', 1) });

    expect(read!.parts[0].weight).toBeCloseTo(1); // 0.4 / 0.4
    expect(read!.score).toBeCloseTo(1);
    expect(read!.direction).toBe('strongly_bullish');
  });

  test('conflicting components cancel toward neutral', () => {
    const read = fuseOutlook({
      technical: technical('bullish', 0.8),
      news: news('bearish', 0.8),
      bias: bias(0),
    });

    // tech 0.4·0.4, news -0.4·0.3 → (0.16-0.12)/1 = 0.04 → neutral
    expect(read!.direction).toBe('neutral');
    expect(Math.abs(read!.score)).toBeLessThan(0.15);
  });

  test('uncertain directions contribute zero score but real confidence', () => {
    const read = fuseOutlook({ technical: technical('uncertain', 0.9) });

    expect(read!.score).toBe(0);
    expect(read!.confidence).toBeCloseTo(0.9);
    expect(read!.direction).toBe('neutral');
  });

  test('bias score is clamped to [-1, 1]', () => {
    const read = fuseOutlook({ bias: bias(2) });
    expect(read!.score).toBeCloseTo(1);
  });
});

describe('buildProjection', () => {
  test('returns null when ATR is not warm', () => {
    expect(buildProjection(candles([1, 2, 3]), '1h', 0.5, 'days')).toBeNull();
  });

  test('projects into the future with a widening cone', () => {
    const flat = candles(Array.from({ length: 50 }, () => 100));

    const cone = buildProjection(flat, '1h', 0.5, 'days')!;

    const lastCandleTime = 49 * 3600;
    expect(cone.center[0]).toEqual({ time: lastCandleTime, value: 100 });
    // 3 days at 1h = 72 bars into the future.
    expect(cone.center[cone.center.length - 1].time).toBe(lastCandleTime + 72 * 3600);
    // Center drifts up (positive score), bounds widen monotonically.
    expect(cone.center[cone.center.length - 1].value).toBeGreaterThan(100);
    const widthMid = cone.upper[1].value - cone.lower[1].value;
    const widthEnd = cone.upper[cone.upper.length - 1].value - cone.lower[cone.lower.length - 1].value;
    expect(widthEnd).toBeGreaterThan(widthMid);
    // ATR of flat spread-1 candles = 2 → final band = 2·√72 each side.
    const expectedBand = 2 * Math.sqrt(72);
    expect(cone.upper[cone.upper.length - 1].value - cone.center[cone.center.length - 1].value).toBeCloseTo(
      expectedBand,
    );
  });

  test('negative score drifts the center down', () => {
    const flat = candles(Array.from({ length: 50 }, () => 100));
    const cone = buildProjection(flat, '1h', -0.8, 'intraday')!;
    expect(cone.center[cone.center.length - 1].value).toBeLessThan(100);
  });

  test('decimates long horizons to a bounded point count', () => {
    const flat = candles(Array.from({ length: 50 }, () => 100), 60); // 1m interval
    const cone = buildProjection(flat, '1m', 0.5, 'weeks')!; // 20160 bars

    expect(cone.center.length).toBeLessThanOrEqual(62);
    expect(cone.center[cone.center.length - 1].time).toBe(49 * 60 + 14 * 86_400);
  });
});
