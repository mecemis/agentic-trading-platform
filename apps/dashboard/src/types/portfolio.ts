// Payload shape behind the Portfolio page, as the gateway serves it
// (GET /api/v1/dashboard/portfolio). Every part comes from portfolio-state-svc;
// a part whose read failed arrives as a DownstreamError.
import type {
  DownstreamError,
  PortfolioBalance,
  PortfolioSnapshotDto,
  PositionDto,
} from '@/types/overview';

/** Decimal fields are serialised as strings by portfolio-state. */
type DecimalString = string;

export interface AssetExposureDto {
  readonly symbol: string;
  readonly net_quantity: DecimalString;
  readonly net_notional: DecimalString;
  /** Fraction of the portfolio, 0..1. */
  readonly weight: number;
  readonly strategy_count: number;
}

export interface StrategyExposureDto {
  readonly strategy_id: string;
  readonly allocated_weight: number;
  readonly current_weight: number;
  readonly position_count: number;
  readonly pnl_contribution: DecimalString;
}

/** portfolio-state GET /portfolio/analytics (fields the page reads) */
export interface PortfolioAnalyticsDto {
  readonly gross_exposure: DecimalString;
  readonly net_exposure: DecimalString;
  readonly concentration_hhi: number;
  readonly asset_exposures: readonly AssetExposureDto[];
  readonly strategy_exposures: readonly StrategyExposureDto[];
}

/** portfolio-state GET /portfolio/allocation (one row) */
export interface AllocationDto {
  readonly strategy_id: string;
  readonly allocated_weight: number;
  readonly current_weight: number;
  readonly max_weight: number;
}

export interface DashboardPortfolio {
  readonly timestamp: string;
  readonly environment: string;
  readonly balance: PortfolioBalance | DownstreamError;
  readonly analytics: PortfolioAnalyticsDto | DownstreamError;
  readonly positions: readonly PositionDto[] | DownstreamError;
  readonly allocations: readonly AllocationDto[] | DownstreamError;
  /** Newest first, as portfolio-state returns them. */
  readonly snapshots: readonly PortfolioSnapshotDto[] | DownstreamError;
}
