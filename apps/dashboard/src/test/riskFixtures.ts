import type { RiskParametersDto } from '@/types/risk';

/** risk-engine's default envelope, as GET /risk/limits reports it. */
export const RISK_PARAMETERS: RiskParametersDto = {
  max_position_pct: 10,
  max_notional: 50_000,
  max_daily_loss_pct: 5,
  max_drawdown_pct: 15,
  max_concurrent_positions: 20,
  max_gross_exposure_pct: 200,
  max_net_exposure_pct: 100,
  stale_data_threshold_s: 60,
  max_per_symbol_leverage_default: 20,
  max_portfolio_aggregate_leverage: 10,
};
