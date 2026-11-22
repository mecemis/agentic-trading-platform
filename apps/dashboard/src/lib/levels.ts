// Mapping from the levels API response and per-pair AI analyses to the chart
// rendering specs consumed by CandlestickChart (price lines + zone bands).

import i18n from '@/i18n';
import type { LevelDto, LevelLineSpec, LevelsResponse, PivotsDto, ZoneDto, ZoneSpec } from '@/types/market';
import type { MarketPairAnalysis } from '@/types/marketAnalysis';

/** S/R levels → price lines. Label carries side + touch count (e.g. "S ×3"). */
export function levelsToLines(levels: readonly LevelDto[]): LevelLineSpec[] {
  return levels.map((level) => ({
    price: level.price,
    kind: level.kind,
    source: 'computed',
    label: `${level.kind === 'support' ? 'S' : 'R'} ×${level.touches}`,
  }));
}

/** Floor pivots → gray dashed price lines (PP, R1–R3, S1–S3). */
export function pivotsToLines(pivots: PivotsDto | null): LevelLineSpec[] {
  if (pivots === null) return [];
  const entries: readonly (readonly [string, number])[] = [
    ['R3', pivots.r3],
    ['R2', pivots.r2],
    ['R1', pivots.r1],
    ['PP', pivots.pp],
    ['S1', pivots.s1],
    ['S2', pivots.s2],
    ['S3', pivots.s3],
  ];
  return entries.map(([label, price]) => ({
    price,
    kind: 'pivot',
    source: 'computed',
    label: `${label} (${pivots.period})`,
  }));
}

/** Accumulation/distribution zones → translucent band specs. */
export function zonesToSpecs(zones: readonly ZoneDto[]): ZoneSpec[] {
  return zones.map((zone) => ({
    low: zone.low,
    high: zone.high,
    kind: zone.kind,
    source: 'computed',
  }));
}

/** AI-proposed supports/resistances → violet dotted price lines. */
export function aiLevelsToLines(analysis: MarketPairAnalysis): LevelLineSpec[] {
  const supports: LevelLineSpec[] = analysis.key_supports.map((level) => ({
    price: level.price,
    kind: 'support',
    source: 'ai',
    label: `AI S (${level.importance})`,
  }));
  const resistances: LevelLineSpec[] = analysis.key_resistances.map((level) => ({
    price: level.price,
    kind: 'resistance',
    source: 'ai',
    label: `AI R (${level.importance})`,
  }));
  return [...supports, ...resistances];
}

/** AI-proposed accumulation/distribution zones → violet band specs. */
export function aiZonesToSpecs(analysis: MarketPairAnalysis): ZoneSpec[] {
  return analysis.zones.map((zone) => ({
    low: zone.low,
    high: zone.high,
    kind: zone.kind,
    source: 'ai',
  }));
}

export interface BiasBadge {
  readonly arrow: string;
  readonly text: string;
  readonly tone: 'up' | 'down' | 'neutral';
  readonly tooltip: string;
}

/** Compact bias summary for the chart status row. */
export function biasBadge(response: LevelsResponse): BiasBadge {
  const { direction, score, notes } = response.bias;
  const arrow = direction === 'up' ? '▲' : direction === 'down' ? '▼' : '◆';
  const key =
    direction === 'up' ? 'markets:chart.biasUp' : direction === 'down' ? 'markets:chart.biasDown' : 'markets:chart.biasFlat';
  return {
    arrow,
    text: i18n.t(key, { score: `${score >= 0 ? '+' : ''}${score.toFixed(2)}` }),
    tone: direction,
    tooltip: notes.join('\n'),
  };
}
