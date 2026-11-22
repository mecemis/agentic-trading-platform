// Fused direction outlook: combine the AI technical read, the AI news
// synthesis and the deterministic indicator bias into one expected-direction
// score, and project it onto the chart as an uncertainty cone (center ray +
// ATR·√bar bounds) starting at the last candle. Advisory visualization only —
// the cone is a diffusion-scaled sketch of the lean, not a price forecast.

import { atrSeries, type LinePoint } from '@/lib/indicators';
import type { BiasDto, CandleDto, ChartInterval } from '@/types/market';
import type { MarketPairAnalysis } from '@/types/marketAnalysis';
import type { AnalysisDirection } from '@/types/news';
import type { NewsSynthesis } from '@/types/newsSynthesis';

export const DIRECTION_SCORES: Record<AnalysisDirection, number> = {
  strongly_bullish: 1,
  bullish: 0.5,
  neutral: 0,
  uncertain: 0,
  bearish: -0.5,
  strongly_bearish: -1,
};

// Component weights, renormalized over whichever components are available.
const WEIGHTS = { technical: 0.4, news: 0.3, bias: 0.3 } as const;

// |score| thresholds for the fused direction label.
const LEAN_THRESHOLD = 0.15;
const STRONG_THRESHOLD = 0.6;

export type OutlookComponentName = keyof typeof WEIGHTS;

export interface OutlookPart {
  readonly name: OutlookComponentName;
  /** Component's own signed score in [-1, 1]. */
  readonly score: number;
  /** Component's own confidence in [0, 1]. */
  readonly confidence: number;
  /** Renormalized weight actually applied. */
  readonly weight: number;
}

export interface FusedOutlookRead {
  /** Fused signed score in [-1, 1]. */
  readonly score: number;
  readonly direction: AnalysisDirection;
  readonly confidence: number;
  readonly parts: readonly OutlookPart[];
}

export function scoreToDirection(score: number): AnalysisDirection {
  if (score >= STRONG_THRESHOLD) return 'strongly_bullish';
  if (score >= LEAN_THRESHOLD) return 'bullish';
  if (score <= -STRONG_THRESHOLD) return 'strongly_bearish';
  if (score <= -LEAN_THRESHOLD) return 'bearish';
  return 'neutral';
}

/**
 * Deterministic weighted blend. Each component contributes its signed score
 * scaled by its confidence; weights renormalize over the available subset so
 * a missing component is missing evidence, not implicit neutrality.
 * Returns null when no component is available.
 */
export function fuseOutlook({
  technical,
  news,
  bias,
}: {
  readonly technical?: MarketPairAnalysis | null;
  readonly news?: NewsSynthesis | null;
  readonly bias?: BiasDto | null;
}): FusedOutlookRead | null {
  const parts: { name: OutlookComponentName; score: number; confidence: number }[] = [];
  if (technical != null) {
    parts.push({
      name: 'technical',
      score: DIRECTION_SCORES[technical.direction],
      confidence: technical.confidence,
    });
  }
  if (news != null) {
    parts.push({ name: 'news', score: DIRECTION_SCORES[news.direction], confidence: news.confidence });
  }
  if (bias != null) {
    const clamped = Math.max(-1, Math.min(1, bias.score));
    parts.push({ name: 'bias', score: clamped, confidence: Math.abs(clamped) });
  }
  if (parts.length === 0) return null;

  const totalWeight = parts.reduce((sum, p) => sum + WEIGHTS[p.name], 0);
  const weighted = parts.map((p) => ({ ...p, weight: WEIGHTS[p.name] / totalWeight }));
  const score = weighted.reduce((sum, p) => sum + p.weight * p.score * p.confidence, 0);
  const confidence = weighted.reduce((sum, p) => sum + p.weight * p.confidence, 0);

  return { score, direction: scoreToDirection(score), confidence, parts: weighted };
}

// --- projection cone ---------------------------------------------------------

export type OutlookHorizon = 'intraday' | 'days' | 'weeks';

const HORIZON_SECONDS: Record<OutlookHorizon, number> = {
  intraday: 12 * 3600,
  days: 3 * 86_400,
  weeks: 14 * 86_400,
};

const INTERVAL_SECONDS: Record<ChartInterval, number> = {
  '1m': 60,
  '5m': 300,
  '15m': 900,
  '30m': 1800,
  '1h': 3600,
  '4h': 14_400,
  '1d': 86_400,
  '1w': 604_800,
};

const ATR_PERIOD = 14;
//: Expected total drift at the horizon = score × this × ATR × √bars.
const DRIFT_FRACTION = 0.5;
const MAX_POINTS = 60;

export interface ProjectionCone {
  readonly center: LinePoint[];
  readonly upper: LinePoint[];
  readonly lower: LinePoint[];
}

/**
 * Build the cone from the last candle into the future. Center drifts linearly
 * to `score × 0.5 × ATR × √N`; bounds widen as ±ATR·√i (diffusion scaling).
 * Points are decimated to at most MAX_POINTS per line. Returns null when the
 * ATR is not warm yet.
 */
export function buildProjection(
  candles: readonly CandleDto[],
  interval: ChartInterval,
  score: number,
  horizon: OutlookHorizon,
): ProjectionCone | null {
  const atrLine = atrSeries(candles, ATR_PERIOD);
  if (atrLine.length === 0 || candles.length === 0) return null;
  const atr = atrLine[atrLine.length - 1].value;
  const last = candles[candles.length - 1];

  const step = INTERVAL_SECONDS[interval];
  const totalBars = Math.max(1, Math.round(HORIZON_SECONDS[horizon] / step));
  const stride = Math.max(1, Math.ceil(totalBars / MAX_POINTS));
  const totalDrift = score * DRIFT_FRACTION * atr * Math.sqrt(totalBars);

  const center: LinePoint[] = [{ time: last.t, value: last.c }];
  const upper: LinePoint[] = [{ time: last.t, value: last.c }];
  const lower: LinePoint[] = [{ time: last.t, value: last.c }];
  for (let i = stride; ; i += stride) {
    const bar = Math.min(i, totalBars);
    const time = last.t + bar * step;
    const mid = last.c + totalDrift * (bar / totalBars);
    const band = atr * Math.sqrt(bar);
    center.push({ time, value: mid });
    upper.push({ time, value: mid + band });
    lower.push({ time, value: mid - band });
    if (bar >= totalBars) break;
  }
  return { center, upper, lower };
}
