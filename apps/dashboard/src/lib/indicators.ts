// Indicator overlays for the candlestick chart, computed client-side from
// the loaded candle series. Values align to candle open time (epoch seconds).
// Every series starts only once its full warm-up window is available (no
// ramp-up distortion) and assumes candles are ascending by time.

import type { CandleDto } from '@/types/market';

export interface LinePoint {
  readonly time: number; // candle open time, epoch seconds
  readonly value: number;
}

/**
 * Simple moving average of close prices. Emits a point only once `period`
 * closes are available, so the line starts `period-1` bars in (no ramp-up
 * distortion). Assumes candles are ascending by time.
 */
export function sma(candles: readonly CandleDto[], period: number): LinePoint[] {
  if (period <= 0 || candles.length < period) return [];
  const out: LinePoint[] = [];
  let windowSum = 0;
  for (let i = 0; i < candles.length; i += 1) {
    windowSum += candles[i].c;
    if (i >= period) windowSum -= candles[i - period].c;
    if (i >= period - 1) out.push({ time: candles[i].t, value: windowSum / period });
  }
  return out;
}

/**
 * Exponential moving average of close prices, seeded from the SMA of the first
 * `period` closes (standard convention). Emits from the seed bar onward.
 */
export function ema(candles: readonly CandleDto[], period: number): LinePoint[] {
  if (period <= 0 || candles.length < period) return [];
  const k = 2 / (period + 1);
  const out: LinePoint[] = [];

  let seed = 0;
  for (let i = 0; i < period; i += 1) seed += candles[i].c;
  let prev = seed / period;
  out.push({ time: candles[period - 1].t, value: prev });

  for (let i = period; i < candles.length; i += 1) {
    prev = candles[i].c * k + prev * (1 - k);
    out.push({ time: candles[i].t, value: prev });
  }
  return out;
}

/** Upper/basis/lower line triplet (Bollinger, Keltner-style channels). */
export interface BandSeries {
  readonly upper: LinePoint[];
  readonly basis: LinePoint[];
  readonly lower: LinePoint[];
}

/**
 * Bollinger Bands: SMA basis ± `mult` population standard deviations of the
 * close over the same window.
 */
export function bollinger(candles: readonly CandleDto[], period: number, mult: number): BandSeries {
  const upper: LinePoint[] = [];
  const basis: LinePoint[] = [];
  const lower: LinePoint[] = [];
  if (period <= 1 || candles.length < period) return { upper, basis, lower };

  for (let i = period - 1; i < candles.length; i += 1) {
    let sum = 0;
    for (let j = i - period + 1; j <= i; j += 1) sum += candles[j].c;
    const mean = sum / period;
    let variance = 0;
    for (let j = i - period + 1; j <= i; j += 1) variance += (candles[j].c - mean) ** 2;
    const std = Math.sqrt(variance / period);
    const time = candles[i].t;
    basis.push({ time, value: mean });
    upper.push({ time, value: mean + mult * std });
    lower.push({ time, value: mean - mult * std });
  }
  return { upper, basis, lower };
}

/**
 * Wilder RSI of closes. Seeded from the simple average of the first `period`
 * gains/losses, then Wilder-smoothed; emits from bar `period` onward.
 */
export function rsiSeries(candles: readonly CandleDto[], period: number): LinePoint[] {
  if (period <= 0 || candles.length < period + 1) return [];
  const out: LinePoint[] = [];

  let avgGain = 0;
  let avgLoss = 0;
  for (let i = 1; i <= period; i += 1) {
    const delta = candles[i].c - candles[i - 1].c;
    avgGain += Math.max(delta, 0);
    avgLoss += Math.max(-delta, 0);
  }
  avgGain /= period;
  avgLoss /= period;

  const toRsi = (gain: number, loss: number): number => {
    if (loss === 0) return gain === 0 ? 50 : 100;
    return 100 - 100 / (1 + gain / loss);
  };
  out.push({ time: candles[period].t, value: toRsi(avgGain, avgLoss) });

  for (let i = period + 1; i < candles.length; i += 1) {
    const delta = candles[i].c - candles[i - 1].c;
    avgGain = (avgGain * (period - 1) + Math.max(delta, 0)) / period;
    avgLoss = (avgLoss * (period - 1) + Math.max(-delta, 0)) / period;
    out.push({ time: candles[i].t, value: toRsi(avgGain, avgLoss) });
  }
  return out;
}

/**
 * Daily-anchored VWAP: cumulative Σ(typical price × volume) / Σ(volume),
 * reset at each UTC day boundary. Bars inside a day with zero cumulative
 * volume emit no point.
 */
export function vwapDaily(candles: readonly CandleDto[]): LinePoint[] {
  const out: LinePoint[] = [];
  const daySeconds = 86_400;
  let currentDay = -1;
  let cumPv = 0;
  let cumVol = 0;

  for (const candle of candles) {
    const day = Math.floor(candle.t / daySeconds);
    if (day !== currentDay) {
      currentDay = day;
      cumPv = 0;
      cumVol = 0;
    }
    const typical = (candle.h + candle.l + candle.c) / 3;
    cumPv += typical * candle.v;
    cumVol += candle.v;
    if (cumVol > 0) out.push({ time: candle.t, value: cumPv / cumVol });
  }
  return out;
}

/** Wilder ATR series; emits from bar `period` onward (needs a prior close). */
export function atrSeries(candles: readonly CandleDto[], period: number): LinePoint[] {
  if (period <= 0 || candles.length < period + 1) return [];
  const trueRanges: number[] = [];
  for (let i = 1; i < candles.length; i += 1) {
    const prevClose = candles[i - 1].c;
    trueRanges.push(
      Math.max(candles[i].h - candles[i].l, Math.abs(candles[i].h - prevClose), Math.abs(candles[i].l - prevClose)),
    );
  }
  let atr = 0;
  for (let j = 0; j < period; j += 1) atr += trueRanges[j];
  atr /= period;

  const out: LinePoint[] = [{ time: candles[period].t, value: atr }];
  for (let j = period; j < trueRanges.length; j += 1) {
    atr = (atr * (period - 1) + trueRanges[j]) / period;
    out.push({ time: candles[j + 1].t, value: atr });
  }
  return out;
}

/**
 * ATR channel (Keltner-style): EMA basis ± `mult` × ATR. Emits only where
 * both the EMA and the ATR are warmed up.
 */
export function atrChannel(
  candles: readonly CandleDto[],
  emaPeriod: number,
  atrPeriod: number,
  mult: number,
): { upper: LinePoint[]; lower: LinePoint[] } {
  const emaLine = ema(candles, emaPeriod);
  const atrLine = atrSeries(candles, atrPeriod);
  const atrByTime = new Map(atrLine.map((p) => [p.time, p.value]));

  const upper: LinePoint[] = [];
  const lower: LinePoint[] = [];
  for (const point of emaLine) {
    const atr = atrByTime.get(point.time);
    if (atr === undefined) continue;
    upper.push({ time: point.time, value: point.value + mult * atr });
    lower.push({ time: point.time, value: point.value - mult * atr });
  }
  return { upper, lower };
}
