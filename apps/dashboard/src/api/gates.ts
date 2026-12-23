// Promotion gate settings as promotion-svc serves them. A module of its own:
// tests mock '@/api/client', and GATE_KEYS is a value the Settings card needs.

/** The seven gates an operator may tune per step. */
export const GATE_KEYS = [
  'min_trades',
  'min_sharpe',
  'max_drawdown_pct',
  'min_win_rate',
  'min_profit_factor',
  'min_psr',
  'min_dsr',
] as const;
export type GateKey = (typeof GATE_KEYS)[number];
export type GateValues = Readonly<Record<GateKey, number>>;
export type GateStep = 'backtested' | 'approved';

/** promotion-svc's gate settings: each step's values, its defaults, and the bounds of each gate. */
export interface PromotionGatesView {
  readonly stages: Readonly<
    Record<GateStep, { readonly values: GateValues; readonly defaults: GateValues; readonly custom: boolean }>
  >;
  readonly bounds: Readonly<Record<GateKey, { readonly min: number; readonly max: number; readonly integer: boolean }>>;
}
