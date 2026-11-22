import { describe, expect, test } from 'vitest';
import { botPlanToLines, botPlanToZones, rewardRisk, weightedEntry } from './botPlan';
import type { BotTradePlan } from '@/types/chartBots';

const PLAN: BotTradePlan = {
  side: 'long',
  thesis: 'ladder into demand',
  confidence: 0.55,
  horizon: 'days',
  entry_ladder: [
    { price_low: 62500, price_high: 62900, weight: 0.3, rationale: 'upper shelf' },
    { price_low: 61900, price_high: 62300, weight: 0.3, rationale: 'mid' },
    { price_low: 61200, price_high: 61600, weight: 0.4, rationale: 'deep' },
  ],
  exit_ladder: [
    { price: 64300, weight: 0.5, rationale: 'supply' },
    { price: 65600, weight: 0.5, rationale: 'range high' },
  ],
  stop: { price: 60400, kind: 'fixed', trail_atr_mult: null, rationale: 'below ladder' },
  time_stop_bars: 168,
  invalidation_price: 60800,
  invalidation_reason: 'structure break',
  risks: ['overhead supply'],
  disclaimer: 'paper only',
};

describe('botPlanToZones', () => {
  test('maps each entry tranche to a bot-sourced accumulation band', () => {
    const zones = botPlanToZones(PLAN);
    expect(zones).toHaveLength(3);
    expect(zones.every((z) => z.source === 'bot' && z.kind === 'accumulation')).toBe(true);
    expect(zones[0]).toMatchObject({ low: 62500, high: 62900 });
  });
});

describe('botPlanToLines', () => {
  test('emits TP lines, a stop and an invalidation, all bot-sourced', () => {
    const lines = botPlanToLines(PLAN);
    // 2 TPs + stop + invalidation
    expect(lines).toHaveLength(4);
    expect(lines.every((l) => l.source === 'bot')).toBe(true);
    const labels = lines.map((l) => l.label);
    expect(labels).toContain('Bot TP1 (50%)');
    expect(labels).toContain('Bot stop');
    expect(labels).toContain('Bot invalidation');
  });

  test('labels a trailing stop with its ATR multiple', () => {
    const trailing: BotTradePlan = {
      ...PLAN,
      stop: { price: 60400, kind: 'trailing', trail_atr_mult: 2, rationale: 'trail' },
    };
    const stopLine = botPlanToLines(trailing).find((l) => l.label.startsWith('Bot stop'));
    expect(stopLine?.label).toBe('Bot stop (trail 2×ATR)');
  });

  test('a hold plan (empty TP ladder) draws only stop + invalidation', () => {
    const hold: BotTradePlan = {
      ...PLAN,
      exit_ladder: [],
      stop: { price: 60400, kind: 'trailing', trail_atr_mult: 2, rationale: 'trail' },
    };
    const lines = botPlanToLines(hold);
    expect(lines).toHaveLength(2); // no TP lines
    expect(lines.map((l) => l.label)).toEqual([expect.stringContaining('Bot stop'), 'Bot invalidation']);
  });
});

describe('weightedEntry', () => {
  test('is the capital-weighted average of band midpoints', () => {
    // 0.3*62700 + 0.3*62100 + 0.4*61400 = 18810 + 18630 + 24560 = 62000
    expect(weightedEntry(PLAN)).toBeCloseTo(62000, 6);
  });
});

describe('rewardRisk', () => {
  test('is weighted TP vs stop over weighted entry vs stop', () => {
    // entry 62000, stop 60400 → risk 1600; avg TP 64950 → reward 2950; R/R ≈ 1.844
    expect(rewardRisk(PLAN)).toBeCloseTo(2950 / 1600, 4);
  });

  test('returns null for a trailing-only plan with no take-profit ladder', () => {
    const hold: BotTradePlan = { ...PLAN, exit_ladder: [] };
    expect(rewardRisk(hold)).toBeNull();
  });

  test('returns null for a hybrid runner (take-profit weights sum < 1)', () => {
    const hybrid: BotTradePlan = {
      ...PLAN,
      exit_ladder: [
        { price: 64300, weight: 0.3, rationale: 'a' },
        { price: 65600, weight: 0.3, rationale: 'b' },
      ],
    };
    expect(rewardRisk(hybrid)).toBeNull();
  });

  test('returns null when the stop is not below entry', () => {
    const broken: BotTradePlan = { ...PLAN, stop: { ...PLAN.stop, price: 63000 } };
    expect(rewardRisk(broken)).toBeNull();
  });
});
